#pragma once

/* Print the "KWS V fw=... git=... slot=... img=... clk=... model=..." line. */
void kws_print_version(void);
/* "confirmed", "test" (MCUboot trial boot) or "none" (built without MCUboot). */
const char *kws_image_state(void);
/* Active MCUboot slot, or -1 without MCUboot. */
int kws_running_slot(void);
