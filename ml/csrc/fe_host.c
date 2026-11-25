/* Host wrapper around lib/kwscore/src/features.c for the C-vs-Python check (ctypes). It drives the streaming
 * API with 160-sample frames, exactly like the firmware consumer. */
#include <stdint.h>
#include <kws/features.h>

/* pcm: n samples. out: room for (n / 320) * 10 floats. Returns the number of columns written. */
int kws_fe_host_columns(const int16_t *pcm, int n, float *out)
{
	static struct kws_fe fe;
	int cols = 0;

	kws_fe_init(&fe);
	for (int i = 0; i + 160 <= n; i += 160) {
		if (kws_fe_push(&fe, pcm + i, 160, out + cols * KWS_FE_COEFFS)) {
			cols++;
		}
	}
	return cols;
}
