/* kws-firmware entry point: banner, model, threads, input. */
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>

#include "kws_app.h"
#include "version.h"

int main(void)
{
	int err;

	kws_print_version();
	err = kws_infer_init();
	if (err != 0) {
		printk("KWS E init failed: %d\n", err);
		return err;
	}
	kws_report_start();
	kws_consumer_start();
	err = kws_producer_start();
	if (err != 0) {
		printk("KWS E producer failed: %d\n", err);
	}
	return err;
}
