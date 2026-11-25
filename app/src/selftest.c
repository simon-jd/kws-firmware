/*
 * Upgrade self-test (CONFIG_KWS_SELFTEST), run from the report thread.
 *
 * The verdict logic is lib/kwscore (kws/selftest.h). Here: feed results, print one KWS U line when decided,
 * and act on it in an MCUboot image:
 *   pass + image unconfirmed (test swap)  -> boot_write_img_confirmed()             act=confirmed
 *   fail + image unconfirmed              -> reboot (KWS_SELFTEST_REBOOT), MCUboot reverts   act=reboot
 *   image already confirmed / no MCUboot  -> report only                                act=none
 */
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#ifdef CONFIG_MCUBOOT_IMG_MANAGER
#include <zephyr/dfu/mcuboot.h>
#endif
#ifdef CONFIG_KWS_SELFTEST_REBOOT
#include <zephyr/sys/reboot.h>
#endif

#include <kws/selftest.h>

#include "kws_app.h"

static const uint8_t expected_top[] = {
#include "expected_top.inc"
};

static struct kws_selftest st;
static bool started, reported;

static const char *act_on(enum kws_selftest_state v, int *err)
{
	*err = 0;
#ifdef CONFIG_MCUBOOT_IMG_MANAGER
	if (!boot_is_img_confirmed()) {
		if (v == KWS_ST_PASS) {
			*err = boot_write_img_confirmed();
			return *err == 0 ? "confirmed" : "confirm_failed";
		}
		return IS_ENABLED(CONFIG_KWS_SELFTEST_REBOOT) ? "reboot" : "unconfirmed";
	}
#else
	ARG_UNUSED(v);
#endif
	return "none";
}

static const char *act = "none";
static int act_err;

void kws_selftest_print(void)
{
	static const char *const names[] = {"running", "pass", "fail"};

	printk("KWS U st=%s checked=%u bad=%u first_bad_w=%d got=%u want=%u act=%s err=%d\n",
	       names[started ? st.state : KWS_ST_RUNNING], st.checked, st.bad,
	       st.bad != 0U ? (int)st.first_bad_w : -1, st.first_bad_got, st.first_bad_want, act, act_err);
}

void kws_selftest_on_result(const struct kws_msg *m)
{
	if (!started) {
		kws_selftest_init(&st, expected_top, ARRAY_SIZE(expected_top), CONFIG_KWS_SELFTEST_WINDOWS,
				  CONFIG_KWS_SELFTEST_MAX_BAD);
		started = true;
	}
	enum kws_selftest_state v = kws_selftest_feed(&st, m->r.w, m->top, m->gap != 0U);

	if (v == KWS_ST_RUNNING || reported) {
		return;
	}
	reported = true;
	act = act_on(v, &act_err);
	kws_selftest_print();

#ifdef CONFIG_KWS_SELFTEST_REBOOT
	if (v == KWS_ST_FAIL && act[0] == 'r') {
		k_msleep(200); /* let the console drain */
		sys_reboot(SYS_REBOOT_COLD);
	}
#endif
}
