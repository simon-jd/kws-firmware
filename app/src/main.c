/* kws-firmware entry point. */
#include <zephyr/kernel.h>

#include "version.h"

int main(void)
{
	kws_print_version();
	return 0;
}
