/* The known clip for the timer input path: raw little-endian int16, 16 kHz mono. */
#include <zephyr/kernel.h>
#include <zephyr/devicetree.h>
#include <zephyr/storage/flash_map.h>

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
/* Internal flash is memory mapped: the ISR copies straight from it. */
#define AUDIO_NODE DT_NODELABEL(audio_partition)
BUILD_ASSERT(CONFIG_KWS_CLIP_SAMPLES * 2 <= DT_REG_SIZE(AUDIO_NODE), "clip larger than the audio partition");
#define CLIP_PTR ((const int16_t *)(DT_REG_ADDR(DT_GPARENT(AUDIO_NODE)) + DT_REG_ADDR(AUDIO_NODE)))
#endif

const int16_t *kws_clip_samples(uint32_t *n)
{
	*n = CONFIG_KWS_CLIP_SAMPLES;
	return CLIP_PTR;
}
