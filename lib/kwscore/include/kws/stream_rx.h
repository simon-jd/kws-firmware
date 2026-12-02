/*
 * When the stream UART ISR wakes the stream (decoder) thread (input path 2, app/src/producer_stream.c).
 *
 * The ISR moves bytes into a byte buffer; the thread decodes them. A frame completes only at its 0x00
 * delimiter (kws/frame_wire.h), so the thread has a frame to deliver only after a chunk that holds one.
 * Waking it for every chunk costs a thread switch per byte on a UART that interrupts once per byte (the
 * MCU-Link VCOM's LPUART), which takes most of the CPU at 1x. The half-full wake keeps bytes without any
 * delimiter (noise) from filling the buffer before the thread drains it.
 */
#ifndef KWS_STREAM_RX_H_
#define KWS_STREAM_RX_H_

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Whether chunk[0..n) holds a frame delimiter. */
static inline bool kws_stream_rx_delim(const uint8_t *chunk, size_t n)
{
	return n > 0U && memchr(chunk, 0x00, n) != NULL;
}

/* Wake the thread: a delimiter arrived, or the buffer holds at least half of its `cap` bytes. */
static inline bool kws_stream_rx_wake(bool delim, size_t used, size_t cap)
{
	return delim || used >= cap / 2U;
}

#ifdef __cplusplus
}
#endif
#endif /* KWS_STREAM_RX_H_ */
