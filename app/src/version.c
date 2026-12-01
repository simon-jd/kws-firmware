/* Firmware identity: the "KWS V" line the host uses to know what is actually running. */
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>

#include "kws_app.h"
#include "kws_git.h" /* generated on every build: app/cmake/kws_git.cmake */
#include "version.h"
#include "model_data.h"

#if defined(CONFIG_MCUBOOT_IMG_MANAGER)
#include <zephyr/dfu/mcuboot.h>
#include <zephyr/storage/flash_map.h>
#endif

const char *kws_image_state(void)
{
#if defined(CONFIG_MCUBOOT_IMG_MANAGER)
	return boot_is_img_confirmed() ? "confirmed" : "test";
#else
	return "none";
#endif
}

int kws_running_slot(void)
{
#if defined(CONFIG_MCUBOOT_IMG_MANAGER)
	/*
	 * boot_fetch_active_slot() returns a flash-area ID (outside the RAM-load modes: the ID of the chosen code
	 * partition), not the MCUboot slot number; map it back to the slot.
	 */
	uint8_t id = boot_fetch_active_slot();

	if (id == PARTITION_ID(slot0_partition)) {
		return 0;
	}
	if (id == PARTITION_ID(slot1_partition)) {
		return 1;
	}
	return -2;
#else
	return -1;
#endif
}

void kws_print_version(void)
{
	/* clip=: CRC-32 of the known clip the timer path replays (none on stream builds); slots=: ring size. */
#if defined(CONFIG_KWS_INPUT_TIMER)
	char clip[9];

	snprintk(clip, sizeof(clip), "%08x", (unsigned int)kws_clip_crc32());
#else
	const char *clip = "none";
#endif

	printk("KWS V fw=%s git=%s slot=%d img=%s clk=%u model=%s clip=%s slots=%u\n", KWS_FW_VERSION,
	       KWS_GIT_DESCRIBE, kws_running_slot(), kws_image_state(),
	       (unsigned int)sys_clock_hw_cycles_per_sec(), KWS_MODEL_SHA8, clip,
	       (unsigned int)CONFIG_KWS_RING_SLOTS);
}
