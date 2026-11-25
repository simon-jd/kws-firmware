/* SPSC frame ring: see include/kws/ring.h for the ownership rules. */
#include <string.h>
#include <zephyr/sys/__assert.h>

#include <kws/ring.h>

void kws_ring_init(struct kws_ring *r, struct kws_frame *slots, uint32_t cap)
{
	__ASSERT(cap >= 2 && (cap & (cap - 1)) == 0, "ring capacity must be a power of two");
	memset(r, 0, sizeof(*r));
	r->slots = slots;
	r->mask = cap - 1;
	atomic_set(&r->head, 0);
	atomic_set(&r->tail, 0);
}

uint32_t kws_ring_capacity(const struct kws_ring *r)
{
	return r->mask + 1;
}

static inline uint32_t level_of(uint32_t head, uint32_t tail)
{
	return head - tail; /* free-running counters: modulo 2^32 */
}

struct kws_frame *kws_ring_produce_begin(struct kws_ring *r)
{
	uint32_t head = (uint32_t)atomic_get(&r->head);
	uint32_t tail = (uint32_t)atomic_get(&r->tail);

	__ASSERT(!r->producing, "produce_begin twice without commit");
	if (level_of(head, tail) > r->mask) {
		return NULL; /* full: the caller drops the incoming frame */
	}
	r->producing = true;
	return &r->slots[head & r->mask];
}

void kws_ring_produce_commit(struct kws_ring *r)
{
	uint32_t head = (uint32_t)atomic_get(&r->head) + 1;
	uint32_t lvl;

	__ASSERT(r->producing, "commit without begin");
	r->producing = false;
	r->rx++;
	/* Publish after the slot write (atomic_set is a full barrier on Zephyr's builtin atomics). */
	atomic_set(&r->head, (atomic_val_t)head);
	lvl = level_of(head, (uint32_t)atomic_get(&r->tail));
	if (lvl > r->hwm) {
		r->hwm = lvl;
	}
}

void kws_ring_produce_drop(struct kws_ring *r, uint32_t seq)
{
	if (r->drop == 0) {
		r->drop_first_seq = seq;
	}
	r->drop_last_seq = seq;
	r->drop++;
	r->rx++;
}

const struct kws_frame *kws_ring_consume_peek(struct kws_ring *r)
{
	uint32_t tail = (uint32_t)atomic_get(&r->tail);
	uint32_t head = (uint32_t)atomic_get(&r->head);

	if (head == tail) {
		return NULL;
	}
	r->consuming = true;
	return &r->slots[tail & r->mask];
}

void kws_ring_consume_release(struct kws_ring *r)
{
	__ASSERT(r->consuming, "release without peek");
	r->consuming = false;
	/* Publish after the consumer is done reading the slot. */
	atomic_set(&r->tail, (atomic_val_t)((uint32_t)atomic_get(&r->tail) + 1));
}

uint32_t kws_ring_level(const struct kws_ring *r)
{
	return level_of((uint32_t)atomic_get(&r->head), (uint32_t)atomic_get(&r->tail));
}

uint32_t kws_ring_hwm(const struct kws_ring *r)
{
	return r->hwm;
}

void kws_ring_snapshot(const struct kws_ring *r, struct kws_ring_snap *out)
{
	uint32_t head = (uint32_t)atomic_get(&r->head);
	uint32_t tail = (uint32_t)atomic_get(&r->tail);

	out->rx = r->rx;
	out->drop = r->drop;
	out->drop_first_seq = r->drop_first_seq;
	out->drop_last_seq = r->drop_last_seq;
	out->hwm = r->hwm;
	out->level = level_of(head, tail);
	out->released = tail - r->tail_base;
}

void kws_ring_reset_counters(struct kws_ring *r)
{
	uint32_t head = (uint32_t)atomic_get(&r->head);
	uint32_t tail = (uint32_t)atomic_get(&r->tail);
	uint32_t lvl = level_of(head, tail);

	/* Queued frames stay; count them as received so rx == released + drop + level still holds. */
	r->rx = lvl;
	r->drop = 0;
	r->drop_first_seq = 0;
	r->drop_last_seq = 0;
	r->hwm = lvl;
	r->tail_base = tail;
}
