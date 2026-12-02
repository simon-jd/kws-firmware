/* ztest: MFCC column phase follows seq. A column ends on every odd seq. */
#include <zephyr/ztest.h>

#include <kws/features.h>

#define FRAME (KWS_FE_HOPLEN / 2) /* 10 ms, one hop is two frames */

static struct kws_fe fe;

static void before(void *unused)
{
	ARG_UNUSED(unused);
	kws_fe_init(&fe);
}

ZTEST_SUITE(kws_fe, NULL, NULL, before, NULL, NULL);

static bool push_frame(uint32_t seq)
{
	int16_t pcm[FRAME];
	float col[KWS_FE_COEFFS];

	for (int i = 0; i < FRAME; i++) {
		pcm[i] = (int16_t)(1000 + (int)seq);
	}
	return kws_fe_push(&fe, pcm, FRAME, col);
}

/* A column is due once the frame is odd and the 512-sample window is full. */
static bool expect_column(uint32_t seq, uint32_t samples)
{
	return (seq & 1U) != 0U && samples >= KWS_FE_WINDOW;
}

ZTEST(kws_fe, test_align_odd_seq_ends_column)
{
	/* seq 0: init already has this phase, so align leaves the push stream unchanged. */
	zassert_equal(fe.since_col, 0);
	kws_fe_align(&fe, 0);
	zassert_equal(fe.since_col, 0);
	zassert_equal(fe.total, 0);
	for (uint32_t seq = 0; seq < 16; seq++) {
		bool col = push_frame(seq);

		zassert_equal(col, expect_column(seq, (seq + 1U) * FRAME), "seq %u", seq);
	}

	/* An odd first seq has to start half a hop in, or the column lands on the even frame. */
	kws_fe_init(&fe);
	kws_fe_align(&fe, 7);
	zassert_equal(fe.since_col, FRAME);
	for (uint32_t n = 0; n < 16; n++) {
		uint32_t seq = 7U + n;
		bool col = push_frame(seq);

		zassert_equal(col, expect_column(seq, (n + 1U) * FRAME), "seq %u", seq);
	}
}

ZTEST(kws_fe, test_align_after_odd_uncovered_hole)
{
	/* Aligned at seq 0. The silence fill is capped, and an even number of silence frames
	 * leaves the phase where the last real frame put it. A hole of 101 has an odd uncovered
	 * part, so the next real seq is odd and must still end a column. align restores that
	 * without touching the samples already pushed.
	 */
	kws_fe_align(&fe, 0);
	for (uint32_t seq = 0; seq < 10; seq++) {
		(void)push_frame(seq);
	}
	zassert_equal(fe.since_col, 0, "seq 9 just ended a column");

	int16_t silence[FRAME] = {0};
	float col[KWS_FE_COEFFS];

	for (int i = 0; i < 4; i++) { /* even stand-in for the capped fill */
		(void)kws_fe_push(&fe, silence, FRAME, col);
	}
	zassert_equal(fe.since_col, 0);
	zassert_true(fe.total >= KWS_FE_WINDOW);

	uint32_t total = fe.total;
	int16_t newest = fe.hist[KWS_FE_WINDOW - 1];

	kws_fe_align(&fe, 111); /* odd seq after an uncovered remainder of 1 */
	zassert_equal(fe.since_col, FRAME);
	zassert_equal(fe.total, total, "align does not count samples");
	zassert_equal(fe.hist[KWS_FE_WINDOW - 1], newest, "align does not change history");
	zassert_true(push_frame(111), "column ends on the odd seq");
	zassert_false(push_frame(112));
	zassert_true(push_frame(113));
}
