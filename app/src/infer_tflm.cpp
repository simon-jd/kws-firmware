/* INT8 DS-CNN inference with TensorFlow Lite Micro (CMSIS-NN kernels on Cortex-M when enabled). */
#include <string.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>

#include <tensorflow/lite/micro/micro_interpreter.h>
#include <tensorflow/lite/micro/micro_mutable_op_resolver.h>
#include <tensorflow/lite/micro/system_setup.h>
#include <tensorflow/lite/schema/schema_generated.h>

#ifdef CONFIG_TFLM_NXP_NEUTRON
#include <tensorflow/lite/micro/kernels/neutron/neutron.h>
#endif

#include "kws_app.h"
#include "labels.h"
#include "model_data.h"

namespace {
alignas(16) uint8_t arena[CONFIG_KWS_ARENA_SIZE];
tflite::MicroInterpreter *interp;
TfLiteTensor *input;
TfLiteTensor *output;
} // namespace

extern "C" int kws_infer_init(void)
{
	tflite::InitializeTarget();
	const tflite::Model *model = tflite::GetModel(kws_model_data);

	if (model->version() != TFLITE_SCHEMA_VERSION) {
		printk("KWS E model schema %u != %d\n", (unsigned int)model->version(), TFLITE_SCHEMA_VERSION);
		return -EINVAL;
	}
#ifdef CONFIG_TFLM_NXP_NEUTRON
	static tflite::MicroMutableOpResolver<3> resolver;
	resolver.AddPad();
	resolver.AddCustom(tflite::GetString_NEUTRON_GRAPH(), tflite::Register_NEUTRON_GRAPH());
#else
	/* The ops ml/tests/test_model.py allows; RESHAPE is folded away by the converter but kept for safety. */
	static tflite::MicroMutableOpResolver<6> resolver;
	resolver.AddConv2D();
	resolver.AddDepthwiseConv2D();
	resolver.AddAveragePool2D();
	resolver.AddReshape();
	resolver.AddFullyConnected();
#endif
	resolver.AddSoftmax();

	static tflite::MicroInterpreter interpreter(model, resolver, arena, sizeof(arena));

	if (interpreter.AllocateTensors() != kTfLiteOk) {
		printk("KWS E AllocateTensors failed (arena %u B)\n", (unsigned int)sizeof(arena));
		return -ENOMEM;
	}
	interp = &interpreter;
	input = interp->input(0);
	output = interp->output(0);
	if (input->type != kTfLiteInt8 || input->bytes != KWS_IN_ROWS * KWS_IN_COLS || output->type != kTfLiteInt8 ||
	    output->bytes != KWS_NUM_LABELS) {
		printk("KWS E model I/O mismatch\n");
		return -EINVAL;
	}
	return 0;
}

extern "C" int kws_infer_run(const int8_t *in, int8_t *out)
{
	if (interp == nullptr) {
		return -ENODEV;
	}
#if CONFIG_KWS_TEST_INFER_FAIL_EVERY
	/* Test builds only. A normal image leaves this option at 0 and does not compile it. */
	static uint32_t windows;

	if (++windows % (uint32_t)CONFIG_KWS_TEST_INFER_FAIL_EVERY == 0U) {
		return -EIO; /* before the output copy, same as a failed Invoke */
	}
#endif
	memcpy(input->data.int8, in, input->bytes);
	if (interp->Invoke() != kTfLiteOk) {
		return -EIO;
	}
	memcpy(out, output->data.int8, output->bytes);
	return 0;
}

extern "C" uint32_t kws_infer_arena_used(void)
{
	return interp != nullptr ? (uint32_t)interp->arena_used_bytes() : 0U;
}
