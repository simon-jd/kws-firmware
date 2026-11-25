/* Wire format codec: see include/kws/frame_wire.h. */
#include <errno.h>
#include <string.h>
#include <zephyr/sys/byteorder.h>

#include <kws/frame_wire.h>

uint16_t kws_crc16_ccitt(const uint8_t *data, size_t len, uint16_t crc)
{
	for (size_t i = 0; i < len; i++) {
		crc ^= (uint16_t)data[i] << 8;
		for (int b = 0; b < 8; b++) {
			crc = (crc & 0x8000) ? (uint16_t)((crc << 1) ^ 0x1021) : (uint16_t)(crc << 1);
		}
	}
	return crc;
}

size_t kws_cobs_encode(const uint8_t *in, size_t n, uint8_t *out)
{
	size_t code_idx = 0, o = 1;
	uint8_t code = 1;

	for (size_t i = 0; i < n; i++) {
		if (in[i] == 0) {
			out[code_idx] = code;
			code_idx = o++;
			code = 1;
		} else {
			out[o++] = in[i];
			if (++code == 0xFF) {
				out[code_idx] = code;
				code_idx = o++;
				code = 1;
			}
		}
	}
	out[code_idx] = code;
	return o;
}

int kws_cobs_decode(const uint8_t *in, size_t n, uint8_t *out, size_t cap)
{
	size_t i = 0, o = 0;

	while (i < n) {
		uint8_t code = in[i++];

		if (code == 0 || i + code - 1 > n) {
			return -EILSEQ;
		}
		for (uint8_t k = 1; k < code; k++) {
			uint8_t b = in[i++];

			if (b == 0) {
				return -EILSEQ;
			}
			if (o >= cap) {
				return -EMSGSIZE;
			}
			out[o++] = b;
		}
		if (code != 0xFF && i < n) {
			if (o >= cap) {
				return -EMSGSIZE;
			}
			out[o++] = 0;
		}
	}
	return (int)o;
}

int kws_wire_encode(const struct kws_wire_frame *f, uint8_t *out, size_t cap)
{
	uint8_t raw[KWS_WIRE_MAX_RAW];
	size_t len;

	if (f->n > KWS_WIRE_SAMPLES) {
		return -EMSGSIZE;
	}
	len = KWS_WIRE_HDR + 2u * f->n + 2u;
	if (cap < len + (len + 253) / 254 + 1) {
		return -EMSGSIZE;
	}
	sys_put_le16(KWS_WIRE_MAGIC, &raw[0]);
	raw[2] = KWS_WIRE_VERSION;
	raw[3] = f->type;
	sys_put_le32(f->seq, &raw[4]);
	sys_put_le32(f->t_host_us, &raw[8]);
	sys_put_le16(f->n, &raw[12]);
	for (uint16_t i = 0; i < f->n; i++) {
		sys_put_le16((uint16_t)f->pcm[i], &raw[KWS_WIRE_HDR + 2 * i]);
	}
	sys_put_le16(kws_crc16_ccitt(raw, len - 2, 0xFFFF), &raw[len - 2]);
	size_t m = kws_cobs_encode(raw, len, out);

	out[m++] = 0;
	return (int)m;
}

int kws_wire_decode(const uint8_t *cobs, size_t len, struct kws_wire_frame *out)
{
	uint8_t raw[KWS_WIRE_MAX_RAW];
	int n = kws_cobs_decode(cobs, len, raw, sizeof(raw));

	if (n < 0) {
		return n == -EMSGSIZE ? -EMSGSIZE : -EILSEQ;
	}
	if (n < KWS_WIRE_HDR + 2) {
		return -EMSGSIZE;
	}
	if (sys_get_le16(&raw[0]) != KWS_WIRE_MAGIC || raw[2] != KWS_WIRE_VERSION) {
		return -EPROTO;
	}
	uint16_t cnt = sys_get_le16(&raw[12]);

	if (cnt > KWS_WIRE_SAMPLES || n != KWS_WIRE_HDR + 2 * cnt + 2) {
		return -EMSGSIZE;
	}
	if (kws_crc16_ccitt(raw, n - 2, 0xFFFF) != sys_get_le16(&raw[n - 2])) {
		return -EBADMSG;
	}
	out->type = raw[3];
	out->seq = sys_get_le32(&raw[4]);
	out->t_host_us = sys_get_le32(&raw[8]);
	out->n = cnt;
	for (uint16_t i = 0; i < cnt; i++) {
		out->pcm[i] = (int16_t)sys_get_le16(&raw[KWS_WIRE_HDR + 2 * i]);
	}
	return 0;
}

void kws_wire_rx_init(struct kws_wire_rx *rx)
{
	memset(rx, 0, sizeof(*rx));
}

uint32_t kws_wire_rx_bad(const struct kws_wire_rx *rx)
{
	return rx->crc + rx->proto + rx->size + rx->cobs + rx->overrun;
}

size_t kws_wire_rx_feed(struct kws_wire_rx *rx, const uint8_t *data, size_t n, struct kws_wire_frame *out,
			bool *got)
{
	*got = false;
	for (size_t i = 0; i < n; i++) {
		uint8_t b = data[i];

		if (b != 0) {
			if (rx->len < sizeof(rx->buf)) {
				rx->buf[rx->len++] = b;
			} else {
				rx->overflow = true;
			}
			continue;
		}
		/* Delimiter: close the current block. */
		if (rx->overflow) {
			rx->overrun++;
		} else if (rx->len > 0) {
			int err = kws_wire_decode(rx->buf, rx->len, out);

			switch (err) {
			case 0:
				rx->ok++;
				*got = true;
				break;
			case -EBADMSG:
				rx->crc++;
				break;
			case -EPROTO:
				rx->proto++;
				break;
			case -EMSGSIZE:
				rx->size++;
				break;
			default:
				rx->cobs++;
				break;
			}
		}
		rx->len = 0;
		rx->overflow = false;
		if (*got) {
			return i + 1;
		}
	}
	return n;
}
