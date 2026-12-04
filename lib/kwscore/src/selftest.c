/* Upgrade self-test verdict: see kws/selftest.h. */
#include <string.h>

#include <kws/selftest.h>

void kws_selftest_init(struct kws_selftest *st, const uint8_t *want, uint32_t n_want, uint32_t need,
		       uint32_t max_bad)
{
	memset(st, 0, sizeof(*st));
	st->want = want;
	st->n_want = n_want;
	st->need = need;
	st->max_bad = max_bad;
	st->state = (n_want == 0U || need == 0U) ? KWS_ST_FAIL : KWS_ST_RUNNING;
}

static void count_bad(struct kws_selftest *st, uint32_t w, uint8_t got, uint8_t want)
{
	if (st->bad == 0U) {
		st->first_bad_w = w;
		st->first_bad_got = got;
		st->first_bad_want = want;
	}
	st->bad++;
}

static enum kws_selftest_state apply(struct kws_selftest *st)
{
	if (st->bad > st->max_bad) {
		st->state = KWS_ST_FAIL;
	} else if (st->checked >= st->need) {
		st->state = KWS_ST_PASS;
	}
	return st->state;
}

enum kws_selftest_state kws_selftest_feed(struct kws_selftest *st, uint32_t w, uint8_t top, bool gap)
{
	if (st->state != KWS_ST_RUNNING || gap) {
		return st->state;
	}
	uint8_t exp = st->want[w % st->n_want];

	st->checked++;
	if (top != exp) {
		count_bad(st, w, top, exp);
	}
	return apply(st);
}

enum kws_selftest_state kws_selftest_feed_failed(struct kws_selftest *st, uint32_t w)
{
	if (st->state != KWS_ST_RUNNING) {
		return st->state;
	}
	uint8_t exp = st->want[w % st->n_want];

	st->checked++;
	count_bad(st, w, KWS_SELFTEST_NO_RESULT, exp);
	return apply(st);
}
