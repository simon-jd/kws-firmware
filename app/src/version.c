/* Firmware identity: the "KWS V" line the host uses to know what is actually running. */
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#include <zephyr/app_version.h>

#include "version.h"
#include "model_data.h"

#if defined(CONFIG_MCUBOOT_IMG_MANAGER)
#include <zephyr/dfu/mcuboot.h>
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
	return (int)boot_fetch_active_slot();
#else
	return -1;
#endif
}

void kws_print_version(void)
{
	printk("KWS V fw=%s git=%s slot=%d img=%s clk=%u model=%s\n", APP_VERSION_STRING,
	       STRINGIFY(APP_BUILD_VERSION), kws_running_slot(), kws_image_state(),
	       (unsigned int)sys_clock_hw_cycles_per_sec(), KWS_MODEL_SHA8);
}
