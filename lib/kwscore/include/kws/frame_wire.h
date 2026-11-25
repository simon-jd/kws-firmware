/*
 * The one wire format for host -> device audio frames (input path 2), mirrored in host/kwshost/frame.py
 * and pinned by the golden vectors in tests/vectors/wire_*.bin.
 *
 * Raw frame, little-endian:
 *   u16 magic 0x464B | u8 version 1 | u8 type | u32 seq | u32 t_host_us | u16 n (<= 160) | i16 pcm[n] | u16 crc
 *   crc = CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) over all previous bytes.
 * On the wire: COBS(raw) followed by one 0x00 delimiter. 336 B raw, at most 339 B on the wire.
 */
#ifndef KWS_FRAME_WIRE_H_
#define KWS_FRAME_WIRE_H_

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define KWS_WIRE_MAGIC     0x464B
#define KWS_WIRE_VERSION   1
#define KWS_WIRE_T_AUDIO   1
#define KWS_WIRE_T_CONTROL 2
#define KWS_WIRE_SAMPLES   160
#define KWS_WIRE_HDR       14
#define KWS_WIRE_MAX_RAW   (KWS_WIRE_HDR + 2 * KWS_WIRE_SAMPLES + 2)           /* 336 */
#define KWS_WIRE_MAX_COBS  (KWS_WIRE_MAX_RAW + (KWS_WIRE_MAX_RAW + 253) / 254) /* 338 */
#define KWS_WIRE_MAX       (KWS_WIRE_MAX_COBS + 1)                             /* 339 */

struct kws_wire_frame {
	uint8_t type;
	uint32_t seq;
	uint32_t t_host_us;
	uint16_t n;
	int16_t pcm[KWS_WIRE_SAMPLES];
};

uint16_t kws_crc16_ccitt(const uint8_t *data, size_t len, uint16_t crc);

/* COBS without the trailing delimiter. encode returns the output length (out needs n + n/254 + 1 bytes);
 * decode returns the output length or -EILSEQ (zero byte / truncated block) or -EMSGSIZE (cap). */
size_t kws_cobs_encode(const uint8_t *in, size_t n, uint8_t *out);
int kws_cobs_decode(const uint8_t *in, size_t n, uint8_t *out, size_t cap);

/* Encode f to COBS + 0x00. Returns the wire length or -EMSGSIZE. */
int kws_wire_encode(const struct kws_wire_frame *f, uint8_t *out, size_t cap);

/* Decode one COBS block (no delimiter). Uses a KWS_WIRE_MAX_RAW stack buffer (size the RX thread for it). 0 on success, or
 * -EILSEQ bad COBS, -EMSGSIZE length/n mismatch, -EPROTO magic/version, -EBADMSG crc. */
int kws_wire_decode(const uint8_t *cobs, size_t len, struct kws_wire_frame *out);

/* Incremental stream decoder: splits on 0x00, rejects bad blocks, resynchronises at the next delimiter. */
struct kws_wire_rx {
	uint8_t buf[KWS_WIRE_MAX_COBS];
	uint16_t len;
	bool overflow;
	uint32_t ok, crc, proto, size, cobs, overrun; /* per-cause counters */
};

void kws_wire_rx_init(struct kws_wire_rx *rx);
/* Consume bytes until one frame completes or the input ends. Returns the bytes consumed; *got is set when
 * *out holds a valid frame (call again with the rest of the input). */
size_t kws_wire_rx_feed(struct kws_wire_rx *rx, const uint8_t *data, size_t n, struct kws_wire_frame *out,
			bool *got);
uint32_t kws_wire_rx_bad(const struct kws_wire_rx *rx);

#ifdef __cplusplus
}
#endif
#endif /* KWS_FRAME_WIRE_H_ */
