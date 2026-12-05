/* Zephyr's Neutron TFLM kernel checks the 3.0 microcode error category in Prepare().
 * SDK 3.3 uses flat per-component error codes. Both branches still return kTfLiteError.
 * Only the diagnostic for an invalid microcode header is selected by this adapter.
 */
#pragma once
#include <NeutronDriver.h>

#define ERROR_CATEGORY_DRIVER_UCODE 1
static inline int GET_ERROR_CATEGORY(NeutronError error)
{
	return GET_ERROR_CODE(error) == DRIVER_UCODE_BAD_VERSION || GET_ERROR_CODE(error) == DRIVER_UCODE_BAD_MAGIC;
}
