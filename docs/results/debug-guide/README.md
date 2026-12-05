# Debug-guide board logs

The board checks of the commands in [`../../review/debug-episode-guide.md`](../../review/debug-episode-guide.md).
Each file is the output of one check as the tools wrote it, NUL bytes from resets, carriage returns and trailing
spaces included (`.gitattributes` keeps git from flagging them). The file names start with the number of the check
the guide refers to.

These logs record the counters of overloaded runs, and some gdb logs print the frames dropped under that overload.
Like the earlier results named in section 6 of the guide, read them after the debugging episode.

The original guide checks used images built from commit `3243967` (banner `git=324396779995`): `bash scripts/build.sh frdm-mcuboot`, `frdm`
and `frdm-stream-vcom` in a clean checkout. The firmware, the scripts and `tests/board/` are the same at the commit
that adds this directory; only documents and host tests changed in between. The board was an FRDM-MCXN947 on its
MCU-Link (CMSIS-DAP), pyOCD 0.46.1 from the repository's `.venv`. For those original checks, scripts on the build host ran the commands.
GDB commands went in on standard input, and the `*-steps.log` files hold each command with its UTC time. Console logs
written by that capture prefix each line with the host's UTC time; `04-run-before.log` and `07-run-before.log` are
written by the guide's own commands (`screen`, and the 921600 Bd reader of section 3.3) and have no times.

The millisecond fields in the original checks’ `*-steps.log` files are unreliable. They come from the build host's `date +%T.%3N`, which
prints the first three digits of the nanoseconds without zero padding, so a time 0.0773 s past the second is written
`.773`; whenever the fraction was under 0.1 s the time is off by up to almost 1 s, and a steps log can appear to go back
in time (`07-steps.log` has `04:18:11.989` and then `04:18:11.100`). The console logs' times are correct. The figures
in the guide are taken from the console logs, except the Ctrl-C exit times in `11c-steps.log` and `11d-steps.log`, which
the capture measured with a monotonic clock and wrote as durations.

| Files | Check |
|---|---|
| `02-flash.log`, `02-console.log` | `bash scripts/flash.sh --clip build/app-frdm`: the clip at the `frdm` layout's audio partition, then the image; the console across the flash (the earlier image's boot, then the new one) |
| `04-steps.log`, `04-run-before.log`, `04-kwshost-check.log` | `port=$(. scripts/lib/vcom.sh && kws_vcom_port)` and `screen -L -Logfile run-before.log "$port" 115200`, started detached (`screen -dmS`); a reset with `bash scripts/flash.sh --reset`; `kws version` and `kws stats` typed through screen; `kwshost check` on that log |
| `05-board-test-m2.log` | `bash scripts/board-test.sh m2 -m m2 --build-dir build/app-frdm-mcuboot -k "test_slow_consumer or test_dropped_seq_range"`: pytest output |
| `07-steps.log`, `07-run-before.log`, `07-gdb.log`, `07-producer-before.log`, `07-send.log`, `07-kwshost-check.log` | the manual VCOM recipe of section 3.3 on `frdm-stream-vcom`: the 921600 Bd reader, `flash.sh --reset`, the VCOM server and GDB pair of section 4.6 with the first-missing-frame probes armed, the sender at `--rate 2.0`; at the first watch stop the prints of section 4.6, then the probes deleted and the run resumed; `kwshost check` on the log |
| `07c-cdc-host.log`, `07c-cdc-console.log` | December 5 USB1 send of five clip loops at 2×, two VCOM shell snapshots, then the host check with all 6,000 frames. The [USB1 image](../README.md#december-5-usb1-cdc-image) was built separately. |
| `07h-board-test-m1.log`, `07h-test_stream_2x.log` | `bash scripts/board-test.sh m1 -m m1 --stream-transport vcom -k test_stream_2x`: pytest output and the test's console log |
| `08-gdb-cmds.log`, `08-attach.log`, `08-console.log` | `west attach -d build/app-frdm-mcuboot --domain app -r pyocd --no-rebuild` with the commands in `08-gdb-cmds.log`; the console for 75 s across the attach |
| `10-steps.log`, `10-west-debug.log`, `10-console.log` | `west debug -d build/app-frdm -r pyocd` |
| `10b-steps.log`, `10b-west-debug.log`, `10b-console.log` | `west debug -d build/app-frdm -r pyocd --tool-opt=-Oreset_type=hardware`, after a reset that showed the image still boots |
| `11a-steps.log`, `11a-server1.log`, `11a-gdb1.log`, `11a-gdb2.log` | `west debugserver -d build/app-frdm -r pyocd --no-rebuild` and the `frdm` GDB command; detach; a second `target remote :3333` without restarting the server; the server's listening ports after each step |
| `11b-steps.log`, `11b-gdb1.log` | the same with `build/app-frdm-stream-vcom`, flashed with `bash scripts/flash.sh build/app-frdm-stream-vcom` |
| `11c-steps.log`, `11c-server1.log`, `11d-steps.log` | the server on a terminal of its own (`frdm`, then `frdm-stream-vcom` for 11d): GDB connects and detaches, Ctrl-C typed in the server's terminal, the server restarted and connected again |
| `10c-cdc-acl.log`, `10c-cdc-console.log`, `10c-cdc-gdb.log`, `10c-cdc-steps.log` | CDC image programmed by GDB, stopped on a VCOM stats request, followed by an eight-frame USB1 check after detach |
| `11e-cdc-acl.log`, `11e-cdc-console.log`, `11e-cdc-gdb.log`, `11e-cdc-server.log`, `11e-cdc-steps.log` | CPU0 connection with the separate pyOCD server and matching CDC ELF, followed by another eight frames after detach |
| `12a-steps.log`, `12a-gdb.log`, `12a-console.log` | the first-missing-frame trace of section 4.6 on `frdm-mcuboot` (separate server with `--domain app`), then `kws inject 250` sent to the console one character every 0.3 s |
| `12a-try2-steps.log`, `12a-try2-console.log` | an earlier try of the same trace, in which `kws inject 250`, sent one character every 5 ms, lost characters both times it was sent |
| `12b-steps.log`, `12b-server.log`, `12b-gdb.log` | six watchpoints at once; then, under `kws inject 250`, the breakpoints, watchpoints and `dprintf` of the table in section 4.6 one at a time |
| `12c-steps.log`, `12c-console.log` | `break kws_sched_on_frame if s->have_seq && seq != s->next_seq` on the running timer image: 40 s before, 40 s armed, 40 s after |

In `07-steps.log`, `11a-steps.log`, `11b-steps.log` and the `12*-steps.log` files, the capture stopped the server with SIGINT and
then SIGTERM. That SIGINT went to a background job of a non-interactive shell, which starts with SIGINT ignored, so it
does not show what Ctrl-C does; `11c-steps.log` and `11d-steps.log` do. `12a-steps.log` waited for an "Old value"
line that the board never printed, so the core stayed halted for about four minutes after the watch stop; the prints
after the stop belong to that stop.

## The one change in the earlier captures: absolute paths

The two paths in `07c-cdc-host.log` have the USB serial number and local capture directory replaced. Its VCOM console log is unchanged. In the original checks only absolute paths of the build host are replaced: the capture's log directory
becomes `<log-dir>`, the checkout `<checkout>`, the west workspace whose `external/` the debug information points
into `<workspace>`, any other path under the home directory starts with `<home>`, and screen's socket directory
`/run/screen/S-<user>`. SHA-256 of the files before the replacement, for comparison with the build host's archive:

| File here | Paths replaced | SHA-256 of the source |
|---|---|---|
| `02-flash.log` | 2 | `90c011f453b6861f78de4efcdbbafe64a057a345b761a3f04bf5950f36bec814` |
| `02-console.log` | 0 | `ba03d2ff92b1756e211f6806146b2e0ce0ff0ac558d99530a90a33cecc7a75af` |
| `04-steps.log` | 1 | `f732d29a6112f4ced4ffb4f61dc0637181635a88519c36dea0fec8df88ea6244` |
| `04-run-before.log` | 0 | `54fb2013642bb36f8f5fb3609381bea345f5a7ede71f30ef99c762bb6a670cc4` |
| `04-kwshost-check.log` | 0 | `71d188b4ccf9a69f245757447ba46300dc0ba68adaab77f1f767d26d282c3d22` |
| `05-board-test-m2.log` | 1 | `d4c012bfd9b918e5a8b89a22a610eadcc53f0d4fb9a1eb03f553895f36e4b979` |
| `07-steps.log` | 1 | `df7ee6a2fff043782442df19854f22398caf7a05bce91e22860022896ef39fb9` |
| `07-run-before.log` | 0 | `8caea7f98162ef7d258048bcb3b1854464531ab3e8432aa714286d59c006f34d` |
| `07-gdb.log` | 18 | `401c3626a90b3f41d2588fcce2d196c29a675dc02e9462ffc291d908544f1ef4` |
| `07-producer-before.log` | 11 | `e5aafc7967a219a9bfd9461d1a7c1d78162562502a4ef1d30ee3f01eae0a8873` |
| `07-send.log` | 0 | `830c8801ae4ed8138ab5834f4e419d0eb60f0f4b649c79117d83a43d27f691a4` |
| `07-kwshost-check.log` | 0 | `623e6e000a883132664edfe98da7e4c5743cb16d26086c13647e2148fc4abe6a` |
| `07c-cdc-host.log` | 2 | `3a55b8c592c21b8f3af8f447a61c3266a3c2783085973d4a0390ba7b41507de5` |
| `07c-cdc-console.log` | 0 | `0dedc2d76da2fc360edd6aba0ece2f9f5d0ddb85405801d0e2e900bff1416053` |
| `07h-board-test-m1.log` | 1 | `cd7085372ca5560a5efa86b8f50914d1d000c729478184e8e695cfeb687b6443` |
| `07h-test_stream_2x.log` | 0 | `7e8d78a7e8762b436354b3f38f2859eab20fa8c07cbaf24cdfaed2282b3434dc` |
| `08-gdb-cmds.log` | 0 | `c700a60257c181c300fc0be4b6951c6acdfc51f35dcc0092b447c11ab959cb3f` |
| `08-attach.log` | 14 | `6fd61170068bdc46a5ed5025d2a99e25f34d45ee96dd34b70de09b4bb88d8d19` |
| `08-console.log` | 0 | `85467ad39222d5035957bcb95eb1e9fa9e3f396c4ac41108e93d5d015633391d` |
| `10-steps.log` | 0 | `da314a49f5e19e3a2ab978c68265d9fef599b245ed69bfee29b890a5bb6a7488` |
| `10-west-debug.log` | 14 | `4c754b93cb968940db8ef8ac0738e9e6602e57609996075e9fae30abca616c19` |
| `10-console.log` | 0 | `56407f2830abca3efc06e17d552a94f7b25493c30ce918a2e190b614b97b7202` |
| `10b-steps.log` | 0 | `f4f76da7b3ddd41f01a1513826c27fa9e5993414924c33f2cd1ea60655bc5e04` |
| `10b-west-debug.log` | 15 | `d1552e264e362c1b6df84c0f41025fbd4f145ffa3b792ab44790b1bc864967e3` |
| `10b-console.log` | 0 | `9b976f85ab139848c84fb0b0f2eef508eb7958f16d1c7d7d28f1e91e436ee78a` |
| `11a-steps.log` | 0 | `0de3d00bb614fc513cb9cc7867220d3f371f026755353b350e276d2e8c0b6d78` |
| `11a-server1.log` | 0 | `de30e3c2e7ac15ac268f86c435a6033f418edebea5d89eabdb5a2b4f556c388e` |
| `11a-gdb1.log` | 4 | `b5982ce6580835c34d69289f9bac747580ef7e06fde6dc5dc88c7328d6e0a83e` |
| `11a-gdb2.log` | 0 | `e774fbc1c52d1f21e2080e1863350a712be5e8dd172ccc7bccf97bed80584c0e` |
| `11b-steps.log` | 0 | `3d568ce39231667d06877e7263f91bdead9b38bf406eddb8ac9de59bd1050968` |
| `11b-gdb1.log` | 4 | `4f68677468e493bf68a7c25b3301d7bf66c263764cf04493ddfc45cf0f823790` |
| `11c-steps.log` | 0 | `8fbba43654dc64a95f4d3e808260896759a215a785d33fcfcd156b5dc9b36ae1` |
| `11c-server1.log` | 0 | `b76b70aafd94ce88b8727298ddbb7b349e15c1a6e8366b3c99352407467d3161` |
| `11d-steps.log` | 0 | `a36ab1e23b8c086f1a17c17f486c91f57fd13d4d582b2402319d93c37a787178` |
| `12a-steps.log` | 1 | `d4ffb9f161ee9d28b0e2a8bda67f2e70990a0a7469f3bf96d0822fddef59ee82` |
| `12a-gdb.log` | 17 | `6b3a8660df9df5e5b57acc6cddf96251d4774c2887e4334a98cf7a54fb1ee123` |
| `12a-console.log` | 0 | `1016b6653b5843a9a836f5ca8d2e3b6313e40b870498ac27f0bd632f51c1cd8d` |
| `12a-try2-steps.log` | 1 | `b3c26385e4751a3736321492bd0b341586222db1bee9582fce9519d37564ecd2` |
| `12a-try2-console.log` | 0 | `3e9f1d601fe1d8bbae94dd3c881b042e5853443d6918517987ff98db6553f842` |
| `12b-steps.log` | 0 | `34b7874e828c4a720cd4e97e4d5920e610ad58134da108f08d94119331f09ad9` |
| `12b-server.log` | 0 | `0b6ca6f13b973c69ea2519f4e9861fb97c714c1ffd78596479cf73ff1968afe3` |
| `12b-gdb.log` | 54 | `495ff6228c2585511c382e402e35c0ea623d826af1e4631f0449e002615cda84` |
| `12c-steps.log` | 0 | `0e444cdcc163d67beb229dcd6d4fd96ed11b4a02296f468f035e366fbe060cba` |
| `12c-console.log` | 0 | `b626248b6771f5c1ff8ef7221a3b44b3d8d103832dafbb6e027971e222f8d5fa` |

## USB1 debugger checks

On December 5, `bash scripts/build.sh frdm-stream` built the CPU0 image from the clean revision
`4d34d7612379cd9c95128511c03bbda1400d8ef2`. The [boot banner](10c-cdc-console.log#L2) identifies that revision.
The binary SHA-256 was `ef9ef0fc6a32068e41ca4af11f7c8790796615b7853692e5daac0430e6b705d5` and
the ELF SHA-256 was `52bb334cf2296d98b6b62d0b5c6da0c3de8e8a4e34131212227de800fab15f12`.
Both files matched their pre-debug hashes after `west debug` and again after the separate server check.

The `10c` files cover programming and debugging with `west debug`. The `11e` files cover the separate
server and GDB on the same boot. In each group, the steps log pairs the GDB commands with the numbered
values in the GDB log and records the USB1 writes after detach. The ACL log shows the effective named-user
permissions on the resolved data tty before those writes. The console log is the separate 115200 Bd MCU-Link
VCOM capture. Both USB1 steps logs timestamp commands with Python's
`datetime.now(timezone.utc).isoformat(timespec='milliseconds')`. Both console logs contain raw serial bytes
without host timestamps. The steps logs join command arguments with spaces and omit shell quoting.
To rerun GDB, copy the command in section 4 of the guide, including the quotes in `-ex 'target remote :3333'`.

The first capture setup stopped before opening VCOM because the serial library required a string
port name. Both debugger connections then completed without a timeout. The separate server was stopped with
SIGINT after GDB exited. Ports 3333 and 3334 were free afterward.

The table gives the SHA-256 of each original. The published files replace the checkout and workspace paths,
USB device serial numbers and the named ACL user. The two VCOM captures are byte-for-byte copies.

| File | Replacements | Original SHA-256 |
|---|---:|---|
| `10c-cdc-steps.log` | 2 | `b3a027cb8d83ff0bb671b3972d80375c0a11ff7c3d782e45af6dd21ed27d0e49` |
| `10c-cdc-gdb.log` | 5 | `dc2df14a57ebb8fada098f76273aa582c58dac8088cb5f2a6c7e95945d6a1b76` |
| `10c-cdc-console.log` | 0 | `652f281338a09f55eb42827ff4ba209951a56450f96ec4c16074443dd79986e2` |
| `10c-cdc-acl.log` | 1 | `93d293471500366e0bbe88b7e2b2ae150e78f7ec602f2ac2f8824176bb29926f` |
| `11e-cdc-steps.log` | 3 | `0f7554975d4f8e64499e1e20e60dacb0ec6b4df8a7e17e789446961bfada7bee` |
| `11e-cdc-gdb.log` | 5 | `e79fe6abf44487df74c14226c84a08a9c795bf21f15344d0ad2a4b4795ce48a0` |
| `11e-cdc-console.log` | 0 | `31fc7915ae3689031bf2cf5fa52d1f13220badb080da5842140b2c67423691c3` |
| `11e-cdc-acl.log` | 1 | `93d293471500366e0bbe88b7e2b2ae150e78f7ec602f2ac2f8824176bb29926f` |
| `11e-cdc-server.log` | 0 | `b83f6d38e53849fec1472cf3c540b6c1870f3c07b621b95cbe447acdbf5f05ed` |
