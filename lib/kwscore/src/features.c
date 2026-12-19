/* Streaming MFCC front end: see include/kws/features.h. Builds in Zephyr and as a plain host shared library. */
#include <math.h>
#include <string.h>

#include <kws/features.h>

#include "features_tables.h"

#if KWS_FE_WIN != KWS_FE_WINDOW || KWS_FE_HOP != KWS_FE_HOPLEN || KWS_FE_NMFCC != KWS_FE_COEFFS
#error "features_tables.h does not match features.h; regenerate with uv run --locked --directory ml python -m kws.features"
#endif

#ifndef KWS_FE_USE_CMSIS_DSP
/* Reference in-place radix-2 complex FFT, N = 256 complex points; used to build the 512-point real FFT. */
#define CN (KWS_FE_NFFT / 2)

static void cfft_ref(float *re, float *im)
{
	for (unsigned int i = 1, j = 0; i < CN; i++) {
		unsigned int bit = CN >> 1;

		for (; j & bit; bit >>= 1) {
			j ^= bit;
		}
		j ^= bit;
		if (i < j) {
			float t = re[i];

			re[i] = re[j];
			re[j] = t;
			t = im[i];
			im[i] = im[j];
			im[j] = t;
		}
	}
	for (unsigned int len = 2; len <= CN; len <<= 1) {
		/* len divides NFFT. k < len/2 keeps the index below NFFT/2. */
		unsigned int stride = KWS_FE_NFFT / len;

		for (unsigned int i = 0; i < CN; i += len) {
			for (unsigned int k = 0; k < len / 2; k++) {
				float wr = kws_fe_twiddle_re[k * stride];
				float wi = kws_fe_twiddle_im[k * stride];
				unsigned int a = i + k, b = i + k + len / 2;
				float xr = re[b] * wr - im[b] * wi;
				float xi = re[b] * wi + im[b] * wr;

				re[b] = re[a] - xr;
				im[b] = im[a] - xi;
				re[a] += xr;
				im[a] += xi;
			}
		}
	}
}

/* Real FFT of x[512] -> out in CMSIS rfft layout: out[0]=DC, out[1]=Nyquist, then (re,im) for bins 1..255. */
static void rfft_ref(const float *x, float *out)
{
	float re[CN], im[CN];

	for (unsigned int n = 0; n < CN; n++) {
		re[n] = x[2 * n];
		im[n] = x[2 * n + 1];
	}
	cfft_ref(re, im);
	out[0] = re[0] + im[0];
	out[1] = re[0] - im[0];
	for (unsigned int k = 1; k < CN; k++) {
		float zr = re[k], zi = im[k], cr = re[CN - k], ci = -im[CN - k];
		float er = 0.5f * (zr + cr), ei = 0.5f * (zi + ci); /* even part */
		float orr = 0.5f * (zi - ci), oi = -0.5f * (zr - cr); /* odd part (times -j) */
		float wr = kws_fe_twiddle_re[k], wi = kws_fe_twiddle_im[k];

		out[2 * k] = er + (orr * wr - oi * wi);
		out[2 * k + 1] = ei + (orr * wi + oi * wr);
	}
}
#endif

void kws_fe_init(struct kws_fe *fe)
{
	memset(fe, 0, sizeof(*fe));
#ifdef KWS_FE_USE_CMSIS_DSP
	arm_rfft_fast_init_f32(&fe->rfft, KWS_FE_NFFT);
#endif
}

void kws_fe_align(struct kws_fe *fe, uint32_t seq)
{
	/* Odd seq ends a column. A frame is half a hop, so it has to find that half already pending. */
	fe->since_col = (seq & 1U) ? (KWS_FE_HOPLEN / 2U) : 0U;
}

void kws_fe_column(struct kws_fe *fe, const int16_t win[KWS_FE_WINDOW], float col[KWS_FE_COEFFS])
{
	float *x = fe->work, *s = fe->spec;
	float power[KWS_FE_NFFT / 2 + 1];
	float logmel[KWS_FE_NMEL];

	for (int i = 0; i < KWS_FE_WINDOW; i++) {
		x[i] = ((float)win[i] * (1.0f / 32768.0f)) * kws_fe_hann[i];
	}
#ifdef KWS_FE_USE_CMSIS_DSP
	arm_rfft_fast_f32(&fe->rfft, x, s, 0);
#else
	rfft_ref(x, s);
#endif
	power[0] = s[0] * s[0];
	power[KWS_FE_NFFT / 2] = s[1] * s[1];
	for (int k = 1; k < KWS_FE_NFFT / 2; k++) {
		power[k] = s[2 * k] * s[2 * k] + s[2 * k + 1] * s[2 * k + 1];
	}
	for (int b = 0; b < KWS_FE_NMEL; b++) {
		const float *w = &kws_fe_mel_w[kws_fe_mel_off[b]];
		const float *p = &power[kws_fe_mel_start[b]];
		float acc = 0.0f;

		for (int i = 0; i < kws_fe_mel_len[b]; i++) {
			acc += w[i] * p[i];
		}
		logmel[b] = logf(acc + KWS_FE_LOG_EPS);
	}
	for (int k = 0; k < KWS_FE_COEFFS; k++) {
		float acc = 0.0f;

		for (int b = 0; b < KWS_FE_NMEL; b++) {
			acc += kws_fe_dct[k][b] * logmel[b];
		}
		col[k] = acc;
	}
}

bool kws_fe_push(struct kws_fe *fe, const int16_t *pcm, size_t n, float col[KWS_FE_COEFFS])
{
	if (n > KWS_FE_HOPLEN) {
		n = KWS_FE_HOPLEN;
	}
	memmove(fe->hist, fe->hist + n, (KWS_FE_WINDOW - n) * sizeof(int16_t));
	memcpy(fe->hist + KWS_FE_WINDOW - n, pcm, n * sizeof(int16_t));
	if (fe->total < (1u << 30)) {
		fe->total += n;
	}
	fe->since_col += n;
	if (fe->since_col < KWS_FE_HOPLEN) {
		return false;
	}
	fe->since_col -= KWS_FE_HOPLEN;
	if (fe->total < KWS_FE_WINDOW) {
		return false;
	}
	kws_fe_column(fe, fe->hist, col);
	return true;
}

void kws_fe_quantize(const float *in, size_t n, float scale, int32_t zero_point, int8_t *out)
{
	float inv = 1.0f / scale;

	for (size_t i = 0; i < n; i++) {
		int32_t q = (int32_t)lrintf(in[i] * inv) + zero_point;

		out[i] = (int8_t)(q < -128 ? -128 : (q > 127 ? 127 : q));
	}
}
