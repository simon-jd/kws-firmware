/* ztest: wire decoder against the golden vectors shared with host/kwshost/frame.py. */
#include <errno.h>
#include <string.h>
#include <zephyr/ztest.h>

#include <kws/frame_wire.h>
#include <kws/stream_rx.h>

static const uint8_t v_ramp[] = {
#include "wire_ramp.bin.inc"
};
static const uint8_t v_dense[] = {
#include "wire_dense.bin.inc"
};
static const uint8_t v_wrap[] = {
#include "wire_wrap.bin.inc"
};
static const uint8_t v_zeros[] = {
#include "wire_zeros.bin.inc"
};
static const uint8_t v_control[] = {
#include "wire_control.bin.inc"
};
static const uint8_t r_overrun[] = {
#include "wire_reject_overrun.bin.inc"
};
static const uint8_t r_cap_then_truncated[] = {
#include "wire_reject_cap_then_truncated.bin.inc"
};
static const uint8_t r_cap_bad_magic[] = {
#include "wire_reject_cap_bad_magic.bin.inc"
};
static const uint8_t r_all_11[] = {
#include "wire_reject_all_11.bin.inc"
};
static const uint8_t r_truncated[] = {
#include "wire_reject_truncated.bin.inc"
};
static const uint8_t r_one_short[] = {
#include "wire_reject_one_short.bin.inc"
};
static const uint8_t r_short[] = {
#include "wire_reject_short.bin.inc"
};
static const uint8_t r_crc[] = {
#include "wire_reject_crc.bin.inc"
};
static const uint8_t r_proto[] = {
#include "wire_reject_proto.bin.inc"
};

/* The same frames as kwshost.frame.GOLDEN. */
static void mk(const char *name, struct kws_wire_frame *f)
{
	memset(f, 0, sizeof(*f));
	f->type = KWS_WIRE_T_AUDIO;
	f->n = KWS_WIRE_SAMPLES;
	if (strcmp(name, "ramp") == 0) {
		for (int i = 0; i < KWS_WIRE_SAMPLES; i++) {
			f->pcm[i] = (int16_t)(uint16_t)(i * 205 - 16384);
		}
	} else if (strcmp(name, "dense") == 0) {
		f->seq = 0x01020304;
		f->t_host_us = 0x05060708;
		for (int i = 0; i < KWS_WIRE_SAMPLES; i++) {
			f->pcm[i] = (int16_t)(uint16_t)(0x0101 * (i + 1));
		}
	} else if (strcmp(name, "wrap") == 0) {
		static const int16_t pat[3] = {0, 32767, -32768};

		f->seq = UINT32_MAX;
		f->t_host_us = UINT32_MAX;
		for (int i = 0; i < KWS_WIRE_SAMPLES; i++) {
			f->pcm[i] = pat[i % 3];
		}
	} else if (strcmp(name, "zeros") == 0) {
		f->seq = 0x01000100;
		f->t_host_us = 1234567;
	} else { /* control */
		f->type = KWS_WIRE_T_CONTROL;
		f->seq = 7;
		f->t_host_us = 10000;
		f->n = 0;
	}
}

static bool same(const struct kws_wire_frame *a, const struct kws_wire_frame *b)
{
	return a->type == b->type && a->seq == b->seq && a->t_host_us == b->t_host_us && a->n == b->n &&
	       memcmp(a->pcm, b->pcm, a->n * sizeof(int16_t)) == 0;
}

static const struct {
	const char *name;
	const uint8_t *data;
	size_t len;
} vecs[] = {
	{"ramp", v_ramp, sizeof(v_ramp)},    {"dense", v_dense, sizeof(v_dense)},
	{"wrap", v_wrap, sizeof(v_wrap)},    {"zeros", v_zeros, sizeof(v_zeros)},
	{"control", v_control, sizeof(v_control)},
};

ZTEST_SUITE(kws_wire, NULL, NULL, NULL, NULL, NULL);

ZTEST(kws_wire, test_crc_known_value)
{
	zassert_equal(kws_crc16_ccitt((const uint8_t *)"123456789", 9, 0xFFFF), 0x29B1);
}

ZTEST(kws_wire, test_golden_vectors)
{
	static uint8_t buf[KWS_WIRE_MAX];

	for (size_t i = 0; i < ARRAY_SIZE(vecs); i++) {
		struct kws_wire_frame want, got;

		mk(vecs[i].name, &want);
		zassert_equal(vecs[i].data[vecs[i].len - 1], 0, "%s: delimiter", vecs[i].name);
		zassert_ok(kws_wire_decode(vecs[i].data, vecs[i].len - 1, &got), "%s: decode", vecs[i].name);
		zassert_true(same(&want, &got), "%s: fields", vecs[i].name);
		int n = kws_wire_encode(&want, buf, sizeof(buf));

		zassert_equal(n, (int)vecs[i].len, "%s: encoded length", vecs[i].name);
		zassert_mem_equal(buf, vecs[i].data, n, "%s: encoder bytes", vecs[i].name);
	}
	zassert_equal(sizeof(v_dense), KWS_WIRE_MAX, "dense vector is the worst case");
}

/* Recompute the CRC of a modified raw frame and COBS-encode it, so only the modified field is wrong. */
static size_t reseal(uint8_t *raw, size_t n, uint8_t *cobs)
{
	uint16_t crc = kws_crc16_ccitt(raw, n - 2, 0xFFFF);

	raw[n - 2] = crc & 0xFF;
	raw[n - 1] = crc >> 8;
	return kws_cobs_encode(raw, n, cobs);
}

ZTEST(kws_wire, test_errors)
{
	static uint8_t raw[KWS_WIRE_MAX_RAW], cobs[KWS_WIRE_MAX];
	struct kws_wire_frame f;
	int n = kws_cobs_decode(v_ramp, sizeof(v_ramp) - 1, raw, sizeof(raw));

	zassert_equal(n, KWS_WIRE_MAX_RAW);
	raw[20] ^= 1;
	size_t m = kws_cobs_encode(raw, n, cobs);

	zassert_equal(kws_wire_decode(cobs, m, &f), -EBADMSG, "crc");
	raw[20] ^= 1;
	raw[2] = 2; /* version */
	m = reseal(raw, n, cobs);
	zassert_equal(kws_wire_decode(cobs, m, &f), -EPROTO, "version");
	raw[2] = KWS_WIRE_VERSION;
	raw[0] ^= 0xFF; /* magic only: the version is right again */
	m = reseal(raw, n, cobs);
	zassert_equal(kws_wire_decode(cobs, m, &f), -EPROTO, "magic");
	raw[0] ^= 0xFF;
	raw[12] = KWS_WIRE_SAMPLES - 1; /* n = 159 in a 160-sample frame */
	m = reseal(raw, n, cobs);
	zassert_equal(kws_wire_decode(cobs, m, &f), -EMSGSIZE, "n/length mismatch");
	raw[12] = KWS_WIRE_SAMPLES;
	m = reseal(raw, n, cobs);
	zassert_ok(kws_wire_decode(cobs, m, &f), "restored frame: each reject above was its field alone");
	m = kws_cobs_encode(raw, 10, cobs);
	zassert_equal(kws_wire_decode(cobs, m, &f), -EMSGSIZE, "short");
	static const uint8_t bad_cobs[] = {0x05, 0x01, 0x02};

	zassert_equal(kws_wire_decode(bad_cobs, sizeof(bad_cobs), &f), -EILSEQ, "truncated COBS block");
}

/* Code byte 0x04 claims three data bytes, but n stops after two (0x01, 0x02). The 0x09 sits one past n.
 * The one_short vector is the same block with a zero in that position, which a decoder that reads in[n]
 * still rejects. This one is accepted by that off-by-one and must be rejected without looking past n.
 */
ZTEST(kws_wire, test_cobs_one_short_does_not_read_past_n)
{
	const uint8_t in[] = {0x04, 0x01, 0x02, 0x09};
	uint8_t out[8];

	zassert_equal(kws_cobs_decode(in, 3, out, sizeof(out)), -EILSEQ);
}

/* Feed a whole buffer in chunks; collect decoded frames. */
static int feed_all(struct kws_wire_rx *rx, const uint8_t *d, size_t n, size_t chunk, struct kws_wire_frame *out,
		    int max)
{
	int got_n = 0;

	for (size_t off = 0; off < n;) {
		size_t len = MIN(chunk, n - off);

		while (len > 0) {
			bool got = false;
			size_t used = kws_wire_rx_feed(rx, d + off, len, &out[got_n < max ? got_n : max - 1], &got);

			off += used;
			len -= used;
			if (got) {
				got_n++;
			}
		}
	}
	return got_n;
}

ZTEST(kws_wire, test_resync_after_garbage)
{
	static uint8_t stream[1200];
	static struct kws_wire_rx rx;
	struct kws_wire_frame out[4], want;
	size_t n = 0;
	static const uint8_t junk[] = "\x13\x37garbage\xff";

	for (int i = 0; i < 3; i++) {
		memcpy(stream + n, junk, sizeof(junk) - 1);
		n += sizeof(junk) - 1;
	}
	stream[n++] = 0;
	memcpy(stream + n, v_ramp, sizeof(v_ramp));
	n += sizeof(v_ramp);
	memcpy(stream + n, "junk", 4); /* no delimiter: corrupts the next frame */
	n += 4;
	memcpy(stream + n, v_wrap, sizeof(v_wrap));
	n += sizeof(v_wrap);
	memcpy(stream + n, v_zeros, sizeof(v_zeros));
	n += sizeof(v_zeros);

	kws_wire_rx_init(&rx);
	zassert_equal(feed_all(&rx, stream, n, 7, out, 4), 2);
	mk("ramp", &want);
	zassert_true(same(&out[0], &want));
	mk("zeros", &want);
	zassert_true(same(&out[1], &want));
	zassert_equal(rx.ok, 2);
	zassert_true(kws_wire_rx_bad(&rx) >= 2);
}

ZTEST(kws_wire, test_truncated)
{
	static struct kws_wire_rx rx;
	struct kws_wire_frame out[2], want;
	static const uint8_t delim = 0;

	kws_wire_rx_init(&rx);
	zassert_equal(feed_all(&rx, v_ramp, 100, 100, out, 2), 0);
	zassert_equal(feed_all(&rx, &delim, 1, 1, out, 2), 0, "truncated frame rejected");
	zassert_equal(kws_wire_rx_bad(&rx), 1);
	zassert_equal(feed_all(&rx, v_ramp, sizeof(v_ramp), 64, out, 2), 1);
	mk("ramp", &want);
	zassert_true(same(&out[0], &want));
}

ZTEST(kws_wire, test_overrun)
{
	static struct kws_wire_rx rx;
	static uint8_t big[KWS_WIRE_MAX + 50];
	struct kws_wire_frame out[2];

	memset(big, 0x11, sizeof(big));
	big[sizeof(big) - 1] = 0;
	kws_wire_rx_init(&rx);
	zassert_equal(feed_all(&rx, big, sizeof(big), 33, out, 2), 0);
	zassert_equal(rx.overrun, 1);
	zassert_equal(feed_all(&rx, v_dense, sizeof(v_dense), 339, out, 2), 1, "recovers after an overrun");
}

/* Same blocks and classes as kwshost.frame.REJECTS. "overrun" is the C counter; Python calls it overflow. */
static uint32_t reject_count(const struct kws_wire_rx *rx, const char *cause)
{
	if (strcmp(cause, "overrun") == 0) {
		return rx->overrun;
	}
	if (strcmp(cause, "size") == 0) {
		return rx->size;
	}
	if (strcmp(cause, "cobs") == 0) {
		return rx->cobs;
	}
	if (strcmp(cause, "proto") == 0) {
		return rx->proto;
	}
	if (strcmp(cause, "crc") == 0) {
		return rx->crc;
	}
	return UINT32_MAX;
}

ZTEST(kws_wire, test_reject_classes)
{
	static const struct {
		const char *name;
		const uint8_t *data;
		size_t len;
		const char *cause;
	} rejects[] = {
		{"overrun", r_overrun, sizeof(r_overrun), "overrun"},
		{"cap_then_truncated", r_cap_then_truncated, sizeof(r_cap_then_truncated), "size"},
		{"cap_bad_magic", r_cap_bad_magic, sizeof(r_cap_bad_magic), "size"},
		{"all_11", r_all_11, sizeof(r_all_11), "cobs"},
		{"truncated", r_truncated, sizeof(r_truncated), "cobs"},
		{"one_short", r_one_short, sizeof(r_one_short), "cobs"},
		{"short", r_short, sizeof(r_short), "size"},
		{"crc", r_crc, sizeof(r_crc), "crc"},
		{"proto", r_proto, sizeof(r_proto), "proto"},
	};

	for (size_t i = 0; i < ARRAY_SIZE(rejects); i++) {
		struct kws_wire_rx rx;
		struct kws_wire_frame frame;
		bool got = true;

		kws_wire_rx_init(&rx);
		size_t used = kws_wire_rx_feed(&rx, rejects[i].data, rejects[i].len, &frame, &got);

		zassert_equal(used, rejects[i].len, "%s: consumed", rejects[i].name);
		zassert_false(got, "%s: no frame", rejects[i].name);
		zassert_equal(reject_count(&rx, rejects[i].cause), 1, "%s: %s", rejects[i].name, rejects[i].cause);
		zassert_equal(kws_wire_rx_bad(&rx), 1, "%s: bad", rejects[i].name);
	}
}

/* When the stream UART ISR wakes the decoder thread (kws/stream_rx.h). A frame completes only at its 0x00
 * delimiter. Waking for every byte instead costs a thread switch per byte, which on the board's VCOM UART (one
 * interrupt per byte) took most of the CPU at 1x and starved the inference thread (docs/results/m1.md).
 */
ZTEST(kws_wire, test_stream_rx_wakes_on_a_delimiter_or_half_full)
{
	uint8_t frame[KWS_WIRE_MAX];
	struct kws_wire_frame f = {.type = KWS_WIRE_T_AUDIO, .seq = 7, .t_host_us = 0, .n = KWS_WIRE_SAMPLES};
	int len = kws_wire_encode(&f, frame, sizeof(frame));

	zassert_true(len > 1, "encode: %d", len);
	for (int i = 0; i < len - 1; i++) {
		zassert_false(kws_stream_rx_delim(&frame[i], 1), "byte %d of %d is not the end of the frame", i, len);
	}
	zassert_false(kws_stream_rx_delim(frame, (size_t)len - 1), "a frame without its delimiter");
	zassert_true(kws_stream_rx_delim(&frame[len - 1], 1), "the delimiter alone");
	zassert_true(kws_stream_rx_delim(frame, (size_t)len), "a whole frame");
	zassert_true(kws_stream_rx_delim(&frame[len - 3], 3), "the end of a frame in a longer chunk");
	zassert_false(kws_stream_rx_delim(frame, 0), "no bytes");

	zassert_true(kws_stream_rx_wake(true, 1, 4096), "a delimiter wakes the thread");
	zassert_false(kws_stream_rx_wake(false, 0, 4096), "nothing buffered");
	zassert_false(kws_stream_rx_wake(false, 2047, 4096), "below half, no delimiter: the frame is not complete");
	zassert_true(kws_stream_rx_wake(false, 2048, 4096), "half full: drain bytes that carry no delimiter");
	zassert_true(kws_stream_rx_wake(false, 4096, 4096), "full");
}
