/* ztest: frame ring ownership, overload (drop-newest) and accounting. */
#include <string.h>
#include <zephyr/kernel.h>
#include <zephyr/random/random.h>
#include <zephyr/ztest.h>

#include <kws/ring.h>

#define CAP 8
static struct kws_frame slots[CAP];
static struct kws_ring ring;

static void fill(struct kws_frame *f, uint32_t seq)
{
	f->seq = seq;
	for (int i = 0; i < KWS_FRAME_SAMPLES; i++) {
		f->pcm[i] = (int16_t)(seq * 31u + (uint32_t)i);
	}
}

static bool check(const struct kws_frame *f, uint32_t seq)
{
	if (f->seq != seq) {
		return false;
	}
	for (int i = 0; i < KWS_FRAME_SAMPLES; i++) {
		if (f->pcm[i] != (int16_t)(seq * 31u + (uint32_t)i)) {
			return false;
		}
	}
	return true;
}

/* Offer one frame: commit if there is room, else drop. Returns true if committed. */
static bool offer(struct kws_ring *r, uint32_t seq)
{
	struct kws_frame *f = kws_ring_produce_begin(r);

	if (f == NULL) {
		kws_ring_produce_drop(r, seq);
		return false;
	}
	fill(f, seq);
	kws_ring_produce_commit(r);
	return true;
}

static void before(void *unused)
{
	ARG_UNUSED(unused);
	memset(slots, 0, sizeof(slots));
	kws_ring_init(&ring, slots, CAP);
}

ZTEST_SUITE(kws_ring, NULL, NULL, before, NULL, NULL);

ZTEST(kws_ring, test_empty_full_boundaries)
{
	zassert_equal(kws_ring_capacity(&ring), CAP);
	zassert_is_null(kws_ring_consume_peek(&ring), "empty ring must return NULL");
	zassert_equal(kws_ring_level(&ring), 0);
	for (uint32_t i = 0; i < CAP; i++) {
		zassert_true(offer(&ring, i), "slot %u should be free", i);
	}
	zassert_equal(kws_ring_level(&ring), CAP);
	zassert_is_null(kws_ring_produce_begin(&ring), "full ring must refuse");
	kws_ring_produce_drop(&ring, CAP);
	for (uint32_t i = 0; i < CAP; i++) {
		const struct kws_frame *f = kws_ring_consume_peek(&ring);

		zassert_not_null(f);
		zassert_true(check(f, i), "FIFO order / content at %u", i);
		kws_ring_consume_release(&ring);
	}
	zassert_is_null(kws_ring_consume_peek(&ring));

	struct kws_ring_snap s;

	kws_ring_snapshot(&ring, &s);
	zassert_equal(s.rx, CAP + 1);
	zassert_equal(s.drop, 1);
	zassert_equal(s.released, CAP);
	zassert_equal(s.level, 0);
}

ZTEST(kws_ring, test_full_drops_newest)
{
	/* Consumer holds slot 0 (seq 0) while the producer overruns the ring. */
	zassert_true(offer(&ring, 0));
	const struct kws_frame *held = kws_ring_consume_peek(&ring);

	zassert_not_null(held);
	for (uint32_t seq = 1; seq < 100; seq++) {
		offer(&ring, seq);
	}
	/* The held slot is untouched: the newest frames were dropped instead. */
	zassert_true(check(held, 0), "held slot overwritten");
	zassert_equal_ptr(kws_ring_consume_peek(&ring), held, "peek must be idempotent");

	struct kws_ring_snap s;

	kws_ring_snapshot(&ring, &s);
	zassert_equal(s.rx, 100);
	zassert_equal(s.drop, 100 - CAP);
	zassert_equal(s.drop_first_seq, CAP, "first dropped seq");
	zassert_equal(s.drop_last_seq, 99, "last dropped seq");
	zassert_equal(s.level, CAP);
	kws_ring_consume_release(&ring);
	/* What remains are seq 1..CAP-1: the oldest frames survive under drop-newest. */
	for (uint32_t seq = 1; seq < CAP; seq++) {
		const struct kws_frame *f = kws_ring_consume_peek(&ring);

		zassert_true(check(f, seq), "seq %u", seq);
		kws_ring_consume_release(&ring);
	}
	zassert_equal(kws_ring_level(&ring), 0);
}

ZTEST(kws_ring, test_wraparound_u32_seq)
{
	/* Free-running indices close to UINT32_MAX must keep working across the wrap. */
	ring.head = (atomic_t)(UINT32_MAX - 3);
	ring.tail = (atomic_t)(UINT32_MAX - 3);
	for (uint32_t i = 0; i < 20; i++) {
		zassert_true(offer(&ring, UINT32_MAX - 5 + i));
		zassert_equal(kws_ring_level(&ring), 1);
		const struct kws_frame *f = kws_ring_consume_peek(&ring);

		zassert_true(check(f, UINT32_MAX - 5 + i));
		kws_ring_consume_release(&ring);
		zassert_equal(kws_ring_level(&ring), 0);
	}
	for (uint32_t i = 0; i < CAP; i++) {
		zassert_true(offer(&ring, i));
	}
	zassert_false(offer(&ring, 99), "full across the index wrap");
}

ZTEST(kws_ring, test_hwm)
{
	for (uint32_t i = 0; i < 5; i++) {
		offer(&ring, i);
	}
	for (uint32_t i = 0; i < 5; i++) {
		kws_ring_consume_peek(&ring);
		kws_ring_consume_release(&ring);
	}
	offer(&ring, 5);
	zassert_equal(kws_ring_hwm(&ring), 5);
	kws_ring_reset_counters(&ring);
	zassert_equal(kws_ring_hwm(&ring), 1, "reset keeps the current level as hwm");

	struct kws_ring_snap s;

	kws_ring_snapshot(&ring, &s);
	zassert_equal(s.rx, 1, "the queued frame stays counted");
	zassert_equal(s.drop, 0);
	zassert_equal(s.released, 0);
	zassert_equal(s.rx, s.released + s.drop + s.level, "invariant survives a reset");
}

/* Seed of test_invariant_random; 0 picks a random one. To replay a failure, build with the printed seed, e.g.
 * west twister ... -x EXTRA_CFLAGS=-DRANDOM_SEED=0x1234abcdU (or edit the default here).
 */
#ifndef RANDOM_SEED
#define RANDOM_SEED 0U
#endif

static uint32_t xorshift32(uint32_t *x)
{
	*x ^= *x << 13;
	*x ^= *x >> 17;
	*x ^= *x << 5;
	return *x;
}

ZTEST(kws_ring, test_invariant_random)
{
	/* Random interleaving against a trivial reference model. */
	uint32_t next_seq = 0, expect_seq = 0, model_level = 0, committed = 0, dropped = 0, released = 0;
	uint32_t model_hwm = 0;
	uint32_t seed = RANDOM_SEED;

	while (seed == 0U) { /* xorshift32 is stuck at 0 */
		seed = sys_rand32_get();
	}
	uint32_t rng = seed;

	TC_PRINT("seed=0x%08x\n", seed);
	for (int step = 0; step < 100000; step++) {
		uint32_t r = xorshift32(&rng) % 3;

		if (r != 0) { /* produce, biased so the ring fills up */
			bool ok = offer(&ring, next_seq);

			zassert_equal(ok, model_level < CAP, "step %d: full/free mismatch", step);
			if (ok) {
				model_level++;
				committed++;
				model_hwm = MAX(model_hwm, model_level);
			} else {
				dropped++;
			}
			next_seq++;
		} else if (model_level > 0) {
			const struct kws_frame *f = kws_ring_consume_peek(&ring);

			zassert_not_null(f);
			/* FIFO: the consumer sees committed seqs in increasing order (holes = drops). */
			zassert_true(f->seq >= expect_seq, "step %d: order", step);
			zassert_true(check(f, f->seq), "step %d: content", step);
			expect_seq = f->seq + 1;
			kws_ring_consume_release(&ring);
			model_level--;
			released++;
		}
		struct kws_ring_snap s;

		kws_ring_snapshot(&ring, &s);
		zassert_equal(s.level, model_level);
		zassert_equal(s.rx, s.released + s.drop + s.level, "step %d: rx == proc + drop + level", step);
		zassert_equal(s.drop, dropped);
		zassert_equal(s.released, released);
		zassert_equal(s.hwm, model_hwm);
		zassert_equal(committed, released + model_level);
	}
}

/* ---- ISR producer vs thread consumer on real hardware timing (QEMU) ---- */

#define ISR_CAP 16
static struct kws_frame isr_slots[ISR_CAP];
static struct kws_ring isr_ring;
static volatile uint32_t isr_seq;
static volatile bool isr_double_owner;

static void producer_isr(struct k_timer *t)
{
	ARG_UNUSED(t);
	struct kws_frame *f = kws_ring_produce_begin(&isr_ring);

	if (f == NULL) {
		kws_ring_produce_drop(&isr_ring, isr_seq++);
		return;
	}
	if (isr_ring.consuming && f == (struct kws_frame *)kws_ring_consume_peek(&isr_ring)) {
		isr_double_owner = true; /* must never happen */
	}
	fill(f, isr_seq++);
	kws_ring_produce_commit(&isr_ring);
}

K_TIMER_DEFINE(prod_timer, producer_isr, NULL);

ZTEST(kws_ring, test_isr_producer)
{
	kws_ring_init(&isr_ring, isr_slots, ISR_CAP);
	isr_seq = 0;
	isr_double_owner = false;

	uint32_t consumed = 0, last = 0, bad = 0;
	bool first = true;
	int64_t end = k_uptime_get() + 2000;

	k_timer_start(&prod_timer, K_MSEC(10), K_MSEC(10)); /* the real frame period */
	while (k_uptime_get() < end) {
		const struct kws_frame *f = kws_ring_consume_peek(&isr_ring);

		if (f == NULL) {
			k_yield();
			continue;
		}
		if (!check(f, f->seq) || (!first && f->seq <= last)) {
			bad++;
		}
		first = false;
		last = f->seq;
		/* Every 64th frame, stall the consumer longer than the ring covers (16 x 10 ms). */
		if ((consumed % 64) == 63) {
			k_busy_wait(250000);
		}
		kws_ring_consume_release(&isr_ring);
		consumed++;
	}
	k_timer_stop(&prod_timer);

	unsigned int key = irq_lock();
	struct kws_ring_snap s;

	kws_ring_snapshot(&isr_ring, &s);
	irq_unlock(key);

	TC_PRINT("isr: rx=%u released=%u drop=%u level=%u hwm=%u\n", s.rx, s.released, s.drop, s.level,
		 s.hwm);
	zassert_equal(bad, 0, "corrupted or reordered frames: %u", bad);
	zassert_false(isr_double_owner, "producer got a slot the consumer holds");
	zassert_true(s.drop > 0, "the stalls must have forced drops");
	zassert_equal(s.rx, s.released + s.drop + s.level, "accounting invariant");
	zassert_equal(s.released, consumed);
	zassert_equal(s.hwm, ISR_CAP);
}
