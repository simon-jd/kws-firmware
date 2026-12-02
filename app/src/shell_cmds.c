/* Shell: kws stats | reset | inject <ms> | features | version */
#include <stdlib.h>
#include <zephyr/shell/shell.h>

#include "kws_app.h"
#include "version.h"

static int cmd_stats(const struct shell *sh, size_t argc, char **argv)
{
	kws_ctl_request_stats();
	return 0;
}

static int cmd_reset(const struct shell *sh, size_t argc, char **argv)
{
	kws_ctl_request_reset();
	shell_print(sh, "kws: counters reset");
	return 0;
}

static int cmd_inject(const struct shell *sh, size_t argc, char **argv)
{
	char *end;
	unsigned long ms = strtoul(argv[1], &end, 10);

	if (*end != '\0' || ms > 10000UL) {
		shell_error(sh, "usage: kws inject <0..10000 ms>");
		return -EINVAL;
	}
	kws_ctl_set_inject((uint32_t)ms);
	shell_print(sh, "kws: inject %lu ms", ms);
	return 0;
}

static int cmd_features(const struct shell *sh, size_t argc, char **argv)
{
	kws_ctl_request_features();
	shell_print(sh, "kws: next window's INT8 features follow as a KWS F line");
	return 0;
}

static int cmd_version(const struct shell *sh, size_t argc, char **argv)
{
	kws_print_version();
	return 0;
}

#ifdef CONFIG_KWS_SELFTEST
static int cmd_selftest(const struct shell *sh, size_t argc, char **argv)
{
	kws_selftest_print();
	return 0;
}
#endif

SHELL_STATIC_SUBCMD_SET_CREATE(kws_cmds,
	SHELL_CMD_ARG(stats, NULL, "print a KWS S line", cmd_stats, 1, 0),
	SHELL_CMD_ARG(reset, NULL,
		      "reset counters (queued frames stay; holes at or before the newest dropped seq are not counted again)",
		      cmd_reset, 1, 0),
	SHELL_CMD_ARG(inject, NULL, "<ms> extra delay after each inference", cmd_inject, 2, 0),
	SHELL_CMD_ARG(features, NULL, "dump the next window's INT8 features", cmd_features, 1, 0),
	SHELL_CMD_ARG(version, NULL, "print the KWS V line", cmd_version, 1, 0),
#ifdef CONFIG_KWS_SELFTEST
	SHELL_CMD_ARG(selftest, NULL, "print the upgrade self-test verdict (KWS U line)", cmd_selftest, 1, 0),
#endif
	SHELL_SUBCMD_SET_END);
SHELL_CMD_REGISTER(kws, &kws_cmds, "keyword spotting", NULL);
