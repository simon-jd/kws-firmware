/*
 * MCXN: keep the flash caches running after a flash erase or program.
 *
 * Zephyr v4.5.0's MCUX flash driver (drivers/flash/soc_flash_mcux.c, clear_flash_caches()) invalidates the caches
 * after every erase and program by setting SYSCON LPCAC_CTRL[CLR_LPCAC] and NVM_CTRL[CLR_FLASH_CACHE], and never
 * writes the bits back to 0. Both are sticky: while set, the cache is held cleared (the MCUX SDK's
 * L1CACHE_InvalidateCodeCache() sets CLR_LPCAC and then clears it for this reason). On the board, after the first
 * flash write every fetch from flash misses: one inference took 296 ms instead of 57.8 ms, the inference thread
 * then never blocked, and the shell thread below it (which carries SMP) starved, so an SMP upload stopped after
 * its first 512-byte write. Writing the two bits back to 0 restores 57.8 ms at once.
 *
 * kws_flash_cache_restore() does that. The inference thread calls it each time it wakes for a frame, so every
 * front end and inference runs with the caches on: a flash operation (an SMP upload chunk, image test, erase, the
 * self-test's boot_write_img_confirmed()) runs in a lower-priority thread, so only while the inference thread is
 * blocked. Restoring after the operation in its own thread is not enough: an MCUmgr command-done hook runs only
 * after the response is sent, and with the caches held cleared the inference thread never blocks long enough for
 * that response to go out (seen on the board: the SMP response stopped after 9 bytes). It also runs once at boot:
 * MCUboot writes flash during a swap and then jumps here without a reset. The driver changes the bits only with
 * interrupts locked, so a restore never lands inside a flash operation.
 */
#include <zephyr/init.h>
#include <zephyr/kernel.h>
#include <soc.h>

#include "kws_app.h"

void kws_flash_cache_restore(void)
{
	unsigned int key = irq_lock();

	SYSCON->LPCAC_CTRL &= ~SYSCON_LPCAC_CTRL_CLR_LPCAC_MASK;
	SYSCON->NVM_CTRL &= ~SYSCON_NVM_CTRL_CLR_FLASH_CACHE_MASK;
	__DSB();
	__ISB();
	irq_unlock(key);
}

static int flash_cache_init(void)
{
	kws_flash_cache_restore();
	return 0;
}

SYS_INIT(flash_cache_init, APPLICATION, 0);
