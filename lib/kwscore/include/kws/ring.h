/*
 * Fixed-slot single-producer / single-consumer frame ring (zero copy).
 *
 * Ownership rules (the reason this file exists):
 *  - A slot belongs to the PRODUCER between kws_ring_produce_begin() and kws_ring_produce_commit().
 *  - A slot belongs to the CONSUMER between kws_ring_consume_peek() and kws_ring_consume_release().
 *  - Otherwise it belongs to nobody; nobody touches it.
 *  - The producer never reclaims a slot: when the ring is full the INCOMING frame is dropped
 *    (kws_ring_produce_drop()), so a slot the consumer holds can never be overwritten.
 *
 * Concurrency: exactly one producer context (e.g. a timer ISR or the USB RX path) and one consumer
 * thread. `head` is written only by the producer, `tail` only by the consumer; both are free-running
 * 32-bit counters, published with atomic_set() (sequentially consistent) after the slot access, so the
 * other side never sees an index before the data it covers.
 * Producer-side counters (rx, drop, hwm, dropped seq range) are written only by the producer; read them
 * for reporting with kws_ring_snapshot() while the producer cannot run (e.g. under irq_lock()).
 */
#ifndef KWS_RING_H_
#define KWS_RING_H_

#include <stdbool.h>
#include <stdint.h>
#include <zephyr/sys/atomic.h>

#ifdef __cplusplus
extern "C" {
#endif

#define KWS_FRAME_SAMPLES 160 /* 10 ms at 16 kHz */

/* kws_frame.flags. Nothing in the firmware reads these bits: a debugger looking
 * at a ring slot uses them to see which producer wrote it.
 */
#define KWS_FRAME_F_STREAM BIT(0) /* host stream path; the timer producer leaves flags 0 */

struct kws_frame {
	uint32_t seq;  /* producer sequence number (timer path) or host sequence number (stream path) */
	uint32_t t_rx; /* cycle counter when the producer committed the frame */
	uint16_t flags;
	uint16_t reserved;
	int16_t pcm[KWS_FRAME_SAMPLES];
};

struct kws_ring {
	struct kws_frame *slots;
	uint32_t mask;   /* capacity - 1, capacity is a power of two */
	atomic_t head;   /* frames committed (producer-owned) */
	atomic_t tail;   /* frames released (consumer-owned) */
	/* producer-owned counters */
	uint32_t rx;     /* frames offered: committed + dropped */
	uint32_t drop;   /* frames dropped because the ring was full */
	uint32_t drop_first_seq; /* seq of the first dropped frame since init/reset (valid if drop > 0) */
	uint32_t drop_last_seq;  /* seq of the most recent dropped frame */
	uint32_t hwm;    /* highest level seen right after a commit */
	uint32_t tail_base; /* tail at the last init/reset: released = tail - tail_base */
	bool producing;  /* a slot is held by the producer (begin without commit) */
	bool consuming;  /* a slot is held by the consumer (peek without release) */
};

struct kws_ring_snap {
	uint32_t rx, drop, drop_first_seq, drop_last_seq, hwm, level, released;
};

/* cap must be a power of two >= 2. */
void kws_ring_init(struct kws_ring *r, struct kws_frame *slots, uint32_t cap);
uint32_t kws_ring_capacity(const struct kws_ring *r);

/* Producer side. begin() returns NULL when the ring is full; the caller must then call produce_drop(). */
struct kws_frame *kws_ring_produce_begin(struct kws_ring *r);
void kws_ring_produce_commit(struct kws_ring *r);
void kws_ring_produce_drop(struct kws_ring *r, uint32_t seq);

/* Consumer side. peek() returns NULL when empty; calling peek() again before release() returns the same slot. */
const struct kws_frame *kws_ring_consume_peek(struct kws_ring *r);
void kws_ring_consume_release(struct kws_ring *r);

/* Either side. */
uint32_t kws_ring_level(const struct kws_ring *r);
uint32_t kws_ring_hwm(const struct kws_ring *r);
void kws_ring_snapshot(const struct kws_ring *r, struct kws_ring_snap *out);
/* Reset counters (rx, drop, hwm, dropped seq range) but keep queued frames. Producer must not run. */
void kws_ring_reset_counters(struct kws_ring *r);

#ifdef __cplusplus
}
#endif
#endif /* KWS_RING_H_ */
