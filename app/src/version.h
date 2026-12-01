#pragma once

/* Print the "KWS V fw=... git=... slot=... img=... clk=... model=... clip=... slots=..." line. */
void kws_print_version(void);
/* "confirmed", "test" (MCUboot trial boot) or "none" (built without MCUboot). */
const char *kws_image_state(void);
/* Running MCUboot slot: 0 (primary) or 1 (secondary); -1 without MCUboot, -2 if the bootloader reports a flash area
 * that is neither slot. */
int kws_running_slot(void);
