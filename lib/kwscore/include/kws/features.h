/*
 * Streaming MFCC front end, bit-for-bit the same recipe as ml/kws/features.py (tables generated from there):
 * 512-sample periodic Hann window, 320-sample hop, 512-point FFT power spectrum, 40 HTK mel bands (20-7600 Hz),
 * natural log(mel + 1e-6), orthonormal DCT-II -> 10 coefficients. A column is produced each time the total number
 * of samples pushed reaches a multiple of 320 (once at least 512 are available), from the newest 512 samples, so a
 * window of the last 49 columns covers the last 16000 samples exactly like the Python end-aligned framing.
 * kws_fe_align() sets that phase from the frame sequence: a column ends on every frame with an odd seq
 * (a frame is KWS_FE_HOPLEN/2 samples; window boundaries fall on seq % 10 == 9). From seq 0, kws_fe_init
 * already has this phase, and kws_fe_push's output for that stream is unchanged.
 *
 * FFT: CMSIS-DSP arm_rfft_fast_f32 when KWS_FE_USE_CMSIS_DSP is defined, otherwise a reference radix-2 FFT
 * (host build for the C-vs-Python check, QEMU).
 */
#ifndef KWS_FEATURES_H_
#define KWS_FEATURES_H_

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef KWS_FE_USE_CMSIS_DSP
#include <arm_math.h>
#endif

#ifdef __cplusplus
extern "C" {
#endif

#define KWS_FE_WINDOW   512
#define KWS_FE_HOPLEN   320
#define KWS_FE_COEFFS   10
#define KWS_FE_COLUMNS  49

struct kws_fe {
	int16_t hist[KWS_FE_WINDOW]; /* newest sample last */
	uint32_t total;              /* samples pushed (saturates far above the window) */
	uint32_t since_col;          /* samples since the last column boundary */
	float work[KWS_FE_WINDOW + 2];
	float spec[KWS_FE_WINDOW + 2];
#ifdef KWS_FE_USE_CMSIS_DSP
	arm_rfft_fast_instance_f32 rfft;
#endif
};

void kws_fe_init(struct kws_fe *fe);
/* Set the column phase from seq. Call before pushing that frame: the push ends a column iff seq is odd
 * (one frame is half a hop). Does not change the sample history or the sample count. */
void kws_fe_align(struct kws_fe *fe, uint32_t seq);
/* Push n samples (n <= 320, a 10 ms frame is 160). Returns true when a new column was written to col. */
bool kws_fe_push(struct kws_fe *fe, const int16_t *pcm, size_t n, float col[KWS_FE_COEFFS]);
/* One column from a linear 512-sample window (used by kws_fe_push and by the host check). */
void kws_fe_column(struct kws_fe *fe, const int16_t win[KWS_FE_WINDOW], float col[KWS_FE_COEFFS]);
/* q = clamp(round(x / scale) + zp, -128, 127). */
void kws_fe_quantize(const float *in, size_t n, float scale, int32_t zero_point, int8_t *out);

#ifdef __cplusplus
}
#endif
#endif /* KWS_FEATURES_H_ */
