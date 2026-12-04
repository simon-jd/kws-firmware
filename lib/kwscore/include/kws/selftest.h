/*
 * Upgrade self-test verdict. A new MCUboot image runs in test mode; it confirms itself only after its
 * results on the known clip match the expected table (top label per window, from the host's
 * expected_results.csv). Pure logic: the caller feeds every result and every failed inference, and acts
 * on the verdict.
 *
 *  - window index w maps to want[w % n_want] (the clip loops every n_want windows);
 *  - windows that touched a sequence gap are not counted (their input is partly silence);
 *  - a window whose inference failed is counted as checked and as a mismatch, whether or not it
 *    touched a gap (the failure is the image's). first_bad_got is KWS_SELFTEST_NO_RESULT;
 *  - more than max_bad mismatches -> KWS_ST_FAIL; `need` counted windows within the budget -> KWS_ST_PASS;
 *  - once decided, the verdict does not change.
 */
#ifndef KWS_SELFTEST_H_
#define KWS_SELFTEST_H_

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum kws_selftest_state {
	KWS_ST_RUNNING = 0,
	KWS_ST_PASS,
	KWS_ST_FAIL,
};

/* Stored in first_bad_got when the window's inference failed and there is no label. */
#define KWS_SELFTEST_NO_RESULT 0xFFU

struct kws_selftest {
	const uint8_t *want;
	uint32_t n_want;
	uint32_t need;
	uint32_t max_bad;
	uint32_t checked;
	uint32_t bad;
	uint32_t first_bad_w;
	uint8_t first_bad_got;
	uint8_t first_bad_want;
	enum kws_selftest_state state;
};

void kws_selftest_init(struct kws_selftest *st, const uint8_t *want, uint32_t n_want, uint32_t need,
		       uint32_t max_bad);

enum kws_selftest_state kws_selftest_feed(struct kws_selftest *st, uint32_t w, uint8_t top, bool gap);

/* Count window w as checked and bad. Same verdict rule as kws_selftest_feed; a sequence gap does not
 * apply (an inference failure is a fault of the image). first_bad_got is KWS_SELFTEST_NO_RESULT.
 */
enum kws_selftest_state kws_selftest_feed_failed(struct kws_selftest *st, uint32_t w);

#ifdef __cplusplus
}
#endif

#endif /* KWS_SELFTEST_H_ */
