/* ztest: upgrade self-test verdict (known clip labels vs the expected table). */
#include <zephyr/kernel.h>
#include <zephyr/ztest.h>

#include <kws/selftest.h>

static const uint8_t want[6] = {0, 1, 2, 3, 4, 5};
static struct kws_selftest st;

static void before(void *unused)
{
	ARG_UNUSED(unused);
	kws_selftest_init(&st, want, ARRAY_SIZE(want), 4, 1);
}

ZTEST_SUITE(kws_selftest, NULL, NULL, before, NULL, NULL);

ZTEST(kws_selftest, test_pass_after_need_windows)
{
	zassert_equal(kws_selftest_feed(&st, 0, 0, false), KWS_ST_RUNNING);
	zassert_equal(kws_selftest_feed(&st, 1, 1, false), KWS_ST_RUNNING);
	zassert_equal(kws_selftest_feed(&st, 2, 2, false), KWS_ST_RUNNING);
	zassert_equal(kws_selftest_feed(&st, 3, 3, false), KWS_ST_PASS);
	zassert_equal(st.checked, 4);
	/* decided: later results do not change the verdict */
	zassert_equal(kws_selftest_feed(&st, 4, 0, false), KWS_ST_PASS);
}

ZTEST(kws_selftest, test_window_index_wraps_with_the_clip)
{
	kws_selftest_init(&st, want, ARRAY_SIZE(want), 3, 0);
	zassert_equal(kws_selftest_feed(&st, 6, 0, false), KWS_ST_RUNNING); /* w 6 == w 0 */
	zassert_equal(kws_selftest_feed(&st, 7, 1, false), KWS_ST_RUNNING);
	zassert_equal(kws_selftest_feed(&st, 11, 5, false), KWS_ST_PASS);
}

ZTEST(kws_selftest, test_gap_windows_are_not_counted)
{
	zassert_equal(kws_selftest_feed(&st, 0, 5, true), KWS_ST_RUNNING);
	zassert_equal(st.checked, 0);
	zassert_equal(st.bad, 0);
}

ZTEST(kws_selftest, test_tolerates_max_bad_then_fails)
{
	zassert_equal(kws_selftest_feed(&st, 0, 9, false), KWS_ST_RUNNING); /* 1 bad: allowed */
	zassert_equal(st.first_bad_w, 0);
	zassert_equal(st.first_bad_got, 9);
	zassert_equal(kws_selftest_feed(&st, 1, 1, false), KWS_ST_RUNNING);
	zassert_equal(kws_selftest_feed(&st, 2, 7, false), KWS_ST_FAIL); /* 2 bad > max_bad 1 */
	zassert_equal(st.bad, 2);
	zassert_equal(st.first_bad_w, 0, "first mismatch is kept");
	zassert_equal(kws_selftest_feed(&st, 3, 3, false), KWS_ST_FAIL);
}

ZTEST(kws_selftest, test_pass_with_allowed_mismatch)
{
	kws_selftest_feed(&st, 0, 0, false);
	kws_selftest_feed(&st, 1, 4, false);
	kws_selftest_feed(&st, 2, 2, false);
	zassert_equal(kws_selftest_feed(&st, 3, 3, false), KWS_ST_PASS);
	zassert_equal(st.bad, 1);
}
