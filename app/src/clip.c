/* The known clip for the timer input path: raw little-endian int16, 16 kHz mono. */
#include <zephyr/kernel.h>
#include <zephyr/devicetree.h>
#include <zephyr/storage/flash_map.h>
#include <zephyr/sys/crc.h>

#include "kws_app.h"

BUILD_ASSERT(CONFIG_KWS_CLIP_SAMPLES % KWS_FRAME_SAMPLES == 0, "clip must be whole frames");

#if defined(CONFIG_KWS_CLIP_EMBEDDED)
/* clip.inc is generated from app/audio/clip.bin as bytes (little-endian int16, like the target). */
static const uint8_t clip[] __aligned(4) = {
#include "clip.inc"
};
BUILD_ASSERT(sizeof(clip) == CONFIG_KWS_CLIP_SAMPLES * sizeof(int16_t), "clip.bin length != KWS_CLIP_SAMPLES");
#define CLIP_PTR ((const int16_t *)clip)
#elif defined(CONFIG_KWS_CLIP_PARTITION)
/*
 * Internal flash is memory mapped: the ISR copies straight from it. DT_REG_ADDR() of a partition is already the
 * CPU address (the devicetree generator applies the ranges of the partitions node and the flash controller).
 */
#define AUDIO_NODE DT_NODELABEL(audio_partition)
BUILD_ASSERT(CONFIG_KWS_CLIP_SAMPLES * 2 <= DT_REG_SIZE(AUDIO_NODE), "clip larger than the audio partition");
#define CLIP_ADDR DT_REG_ADDR(AUDIO_NODE)
#define FLASH_NODE DT_CHOSEN(zephyr_flash)
/* The timer ISR memcpy()s from here every 10 ms: the whole clip must be inside the memory-mapped flash. */
BUILD_ASSERT(CLIP_ADDR >= DT_REG_ADDR(FLASH_NODE) &&
		     CLIP_ADDR + CONFIG_KWS_CLIP_SAMPLES * 2 <= DT_REG_ADDR(FLASH_NODE) + DT_REG_SIZE(FLASH_NODE),
	     "clip address outside the memory-mapped flash");
#define CLIP_PTR ((const int16_t *)CLIP_ADDR)
#endif

const int16_t *kws_clip_samples(uint32_t *n)
{
	*n = CONFIG_KWS_CLIP_SAMPLES;
	return CLIP_PTR;
}

uint32_t kws_clip_crc32(void)
{
	/* Computed once (about 384 KB: tens of ms on the board), then cached for `kws version`. */
	static uint32_t crc;
	static bool done;

	if (!done) {
		uint32_t n;
		const int16_t *p = kws_clip_samples(&n);

		crc = crc32_ieee((const uint8_t *)p, n * sizeof(int16_t));
		done = true;
	}
	return crc;
}
