/* Shared state and interfaces of the kws-firmware application threads. */
#ifndef KWS_APP_H_
#define KWS_APP_H_

#include <stdbool.h>
#include <stdint.h>
#include <zephyr/kernel.h>

#include <kws/ring.h>

#ifdef __cplusplus
extern "C" {
#endif

#define KWS_STRIDE_FRAMES 10  /* 100 ms */
#define KWS_WINDOW_FRAMES 100 /* 1 s */
#define KWS_DEADLINE_US   100000U

/* The frame ring between the producer (ISR) and the inference thread, and its wake-up semaphore. */
extern struct kws_ring kws_ring;
extern struct k_sem kws_frame_sem;

/* Producer (timer path or stream path). */
int kws_producer_start(void);
/* Input-path errors: frames rejected by the wire decoder, bytes lost before it (0 on the timer path). */
void kws_producer_counters(uint32_t *rx_bad, uint32_t *rx_ovr);

/* Known clip (timer path). */
const int16_t *kws_clip_samples(uint32_t *n);
/* CRC-32 (IEEE, as zlib.crc32) of the clip bytes: identifies what the audio partition holds. */
uint32_t kws_clip_crc32(void);

/* Inference (TFLM). */
int kws_infer_init(void);
/* in: 49x10 INT8 features, out: 12 INT8 scores. Returns 0 or a negative errno. */
int kws_infer_run(const int8_t *in, int8_t *out);
uint32_t kws_infer_arena_used(void);

/* Inference thread. */
void kws_consumer_start(void);
uint32_t kws_consumer_stack_unused(void);

/* Shell / control: applied by the inference thread between frames. */
void kws_ctl_request_stats(void);
void kws_ctl_request_reset(void);
void kws_ctl_request_features(void);
void kws_ctl_set_inject(uint32_t ms);
uint32_t kws_ctl_inject(void);

/* Messages to the report thread. */
enum kws_msg_type { KWS_MSG_RESULT, KWS_MSG_STATS };

struct kws_msg {
	uint8_t type;
	uint8_t top;
	int8_t score;
	uint8_t gap;
	uint8_t miss;
	union {
		struct {
			uint32_t w, seq, inf_us;
			uint64_t t_last_us, t_res_us;
		} r;
		struct {
			uint32_t rx, proc, drop, lvl, lost, hwm, run, skip, miss, arena, stack_min;
			uint32_t rx_bad, rx_ovr, old, rst;
			uint32_t dfirst, dlast;
		} s;
	};
};

void kws_report_post(const struct kws_msg *m);
/* Upgrade self-test (selftest.c): fed every result from the report thread; prints KWS U, confirms. */
void kws_selftest_on_result(const struct kws_msg *m);
/* Print the KWS U line (st=running until decided). */
void kws_selftest_print(void);
void kws_report_start(void);

#ifdef __cplusplus
}
#endif
#endif /* KWS_APP_H_ */
