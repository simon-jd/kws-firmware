/*
 * Stream input path: wire frames (COBS + 0x00, see kws/frame_wire.h) from the host on the UART chosen
 * as 'kws,stream-uart' (USB CDC ACM, the MCU-Link VCOM console UART, or uart1 on QEMU).
 *
 *   UART ISR --bytes--> rx byte ring --> stream thread: kws_wire_rx_feed() --frames--> kws_ring
 *
 * The ISR only moves bytes (bytes that do not fit are counted as rx_ovr), and wakes the thread only when a
 * frame delimiter arrives or the byte ring is half full (kws/stream_rx.h). The stream thread runs at a
 * higher priority than the inference thread, so it is the ring's single producer exactly like the timer
 * ISR: a full ring drops the incoming frame (drop-newest) and counts it. Frames with bad COBS, magic,
 * version, length or CRC are counted by the decoder (rx_bad) and never reach the ring. The frame seq is
 * the host's: holes in it (transport loss) show up as lost seqs in the consumer. A new host session from
 * seq 0 is a stream restart only when it lands more than one window (100 frames) behind the seq the
 * consumer expects (kws/sched.h), i.e. after a session of more than 100 frames. After a shorter one the
 * new session's frames up to the old position are discarded as old and the old stream continues.
 * rx_bad / rx_ovr are cumulative ('kws reset' keeps them).
 */
#include <string.h>
#include <zephyr/device.h>
#include <zephyr/devicetree.h>
#include <zephyr/drivers/uart.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#include <zephyr/sys/ring_buffer.h>

#include <kws/frame_wire.h>
#include <kws/stream_rx.h>

#include "kws_app.h"

BUILD_ASSERT(DT_HAS_CHOSEN(kws_stream_uart), "stream input needs a 'kws,stream-uart' chosen node");
BUILD_ASSERT(CONFIG_KWS_STREAM_PRIO < CONFIG_KWS_CONSUMER_PRIO,
	     "the stream thread must preempt the inference thread (single ring producer)");
BUILD_ASSERT(KWS_WIRE_SAMPLES == KWS_FRAME_SAMPLES, "wire frame and ring frame differ in length");

static const struct device *const uart = DEVICE_DT_GET(DT_CHOSEN(kws_stream_uart));

RING_BUF_DECLARE(rx_bytes, CONFIG_KWS_STREAM_RX_BUF);
static K_SEM_DEFINE(rx_sem, 0, 1);
static atomic_t rx_ovr;
static struct kws_wire_rx wire;

static void uart_isr(const struct device *dev, void *user_data)
{
	ARG_UNUSED(user_data);
	bool delim = false;

	uart_irq_update(dev);
	while (uart_irq_rx_ready(dev) > 0) {
		uint8_t *p;
		uint32_t room = ring_buf_put_ptr(&rx_bytes, &p, 0);
		int n;

		if (room == 0U) {
			uint8_t sink[16];

			n = uart_fifo_read(dev, sink, sizeof(sink));
			if (n > 0) {
				atomic_add(&rx_ovr, n);
			}
		} else {
			n = uart_fifo_read(dev, p, room);
			if (n > 0) {
				ring_buf_commit(&rx_bytes, (size_t)n);
				delim = delim || kws_stream_rx_delim(p, (size_t)n);
			}
		}
		if (n <= 0) {
			break;
		}
	}
	if (kws_stream_rx_wake(delim, ring_buf_size_get(&rx_bytes), CONFIG_KWS_STREAM_RX_BUF)) {
		k_sem_give(&rx_sem);
	}
}

static void deliver(const struct kws_wire_frame *wf)
{
	if (wf->type != KWS_WIRE_T_AUDIO) {
		return; /* control frames: none defined for the device yet, so none marks a session start */
	}
	struct kws_frame *f = kws_ring_produce_begin(&kws_ring);

	if (f == NULL) {
		kws_ring_produce_drop(&kws_ring, wf->seq);
		return;
	}
	/* A short frame (n < 160, the end of a host clip) is zero-padded. */
	memcpy(f->pcm, wf->pcm, wf->n * sizeof(int16_t));
	memset(&f->pcm[wf->n], 0, (KWS_FRAME_SAMPLES - wf->n) * sizeof(int16_t));
	f->seq = wf->seq;
	f->flags = KWS_FRAME_F_STREAM; /* debugger mark on the slot; nothing reads flags */
	f->t_rx = k_cycle_get_32();
	kws_ring_produce_commit(&kws_ring);
	k_sem_give(&kws_frame_sem);
}

static void stream(void *a, void *b, void *c)
{
	ARG_UNUSED(a);
	ARG_UNUSED(b);
	ARG_UNUSED(c);
	static struct kws_wire_frame wf;

	for (;;) {
		uint8_t *p;
		uint32_t n;

		(void)k_sem_take(&rx_sem, K_FOREVER);
		while ((n = ring_buf_get_ptr(&rx_bytes, &p, 0)) > 0U) {
			size_t off = 0;

			while (off < n) {
				bool got = false;

				off += kws_wire_rx_feed(&wire, &p[off], n - off, &wf, &got);
				if (got) {
					deliver(&wf);
				}
			}
			ring_buf_consume(&rx_bytes, n);
		}
	}
}

K_THREAD_STACK_DEFINE(stream_stack, CONFIG_KWS_STREAM_STACK);
static struct k_thread stream_thread;

void kws_producer_counters(uint32_t *rx_bad, uint32_t *rx_ovr_out)
{
	*rx_bad = kws_wire_rx_bad(&wire);
	*rx_ovr_out = (uint32_t)atomic_get(&rx_ovr);
}

int kws_producer_start(void)
{
	int err;

	if (!device_is_ready(uart)) {
		return -ENODEV;
	}
	kws_wire_rx_init(&wire);
	k_thread_create(&stream_thread, stream_stack, K_THREAD_STACK_SIZEOF(stream_stack), stream, NULL, NULL,
			NULL, CONFIG_KWS_STREAM_PRIO, 0, K_NO_WAIT);
	k_thread_name_set(&stream_thread, "kws_stream");
	err = uart_irq_callback_user_data_set(uart, uart_isr, NULL);
	if (err != 0) {
		return err;
	}
	uart_irq_rx_enable(uart);
	/* Once per boot, after RX is on. The host must not write before this:
	 * bytes already waiting in the tty arrive in one burst and overflow the byte ring.
	 */
	printk("KWS I stream=ready\n");
	return 0;
}
