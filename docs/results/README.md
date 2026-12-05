# Firmware revisions in the results

## Board logs

The firmware prints its build-time Git revision at boot. The table gives the corresponding source
commit in this history where available. Each link points to one recorded banner. A banner captured
during programming can identify the previously running image. Use the result page for the image
and configuration used in a particular measurement. A `-dirty` suffix indicates local changes at build time.

| Banner revision | Source commit in this history | Example log |
|---|---|---|
| `09468c926547` | Outside this main history | [m1/2026-12-02T130842Z-test_stream_2x.log:3](m1/2026-12-02T130842Z-test_stream_2x.log#L3) |
| `226d2986ac3f` | `39caf2cd1a03d8ed65bf33fe74918acfe0a397f1` | [m0/2026-12-03T202611Z-stream-cdc.log:11](m0/2026-12-03T202611Z-stream-cdc.log#L11) |
| `2b4ee94fc992` | Outside this main history | [m1/2026-12-02T130214Z-test_stream_2x.log:3](m1/2026-12-02T130214Z-test_stream_2x.log#L3) |
| `311426514583` | Outside this main history | [m0/2026-12-02T162512Z-test_banner.log:37](m0/2026-12-02T162512Z-test_banner.log#L37) |
| `317769be6891` | `8dbf476897c717f9471b4c468f20021234d71172` | [m2/ring8/2026-12-02T180820Z-test_slow_consumer-250.log:77](m2/ring8/2026-12-02T180820Z-test_slow_consumer-250.log#L77) |
| `324396779995` | `9346f4cb35f05831bfe4582933f77e164d05ca0d` | [debug-guide/02-console.log:43](debug-guide/02-console.log#L43) |
| `329673319b77` | Outside this main history | [m1/2026-12-02T110800Z-test_stream_2x.log:3](m1/2026-12-02T110800Z-test_stream_2x.log#L3) |
| `3cc1d38e6d42` | `762801a5daba18ca7383651c1864e7cad2f89dcd` | [m2/2026-12-02T182005Z-test_dropped_seq_range.log:37](m2/2026-12-02T182005Z-test_dropped_seq_range.log#L37) |
| `41cd2bbbb566` | Outside this main history | [m0/2026-12-03T195747Z-test_running_image_after_power_cycle.log:120](m0/2026-12-03T195747Z-test_running_image_after_power_cycle.log#L120) |
| `4760bd5f104b` | Outside this main history | [m3/2026-12-03T200227Z-test_flash_erase_keeps_inference_speed.log:88](m3/2026-12-03T200227Z-test_flash_erase_keeps_inference_speed.log#L88) |
| `55b78b666753` | `2f2c6228b53cc7a80167b500ec720a8edcb73afd` | [debug-guide/02-console.log:40](debug-guide/02-console.log#L40) |
| `75d9ec0178e2` | Outside this main history | [m0/2026-12-02T082049Z-reset-hw.log:22](m0/2026-12-02T082049Z-reset-hw.log#L22) |
| `9c2e26b44cbe` | `fe76bd06b87d5e24ff3c5fc1aa13d96ff99702e4` | [m1/2026-12-02T162744Z-test_stream_2x.log:3](m1/2026-12-02T162744Z-test_stream_2x.log#L3) |
| `9ef9c69ff5c6` | `f37a89d181d38cafad56c3fb478fd4149688945f` | [m4/2026-12-03T224313Z-test_cpu_stage_timing.log:95](m4/2026-12-03T224313Z-test_cpu_stage_timing.log#L95) |
| `a6a523384860` | Outside this main history | [m0/2026-12-02T104555Z-test_banner.log:86](m0/2026-12-02T104555Z-test_banner.log#L86) |
| `b496a038ea51-dirty` | Outside this main history | [m3/2026-12-02T195236Z-test_flash_erase_keeps_inference_speed.log:96](m3/2026-12-02T195236Z-test_flash_erase_keeps_inference_speed.log#L96) |
| `bcaaf3208b51` | Outside this main history | [m1/2026-12-02T114552Z-test_stream_2x.log:3](m1/2026-12-02T114552Z-test_stream_2x.log#L3) |
| `c2dbf2a7d044` | `4e21797be9d866806a8586ab62b4577633e8661d` | [m0/2026-12-02T162512Z-test_banner.log:80](m0/2026-12-02T162512Z-test_banner.log#L80) |
| `cb48a109e66a` | Outside this main history | [m0/2026-12-02T080905Z-r1-02.log:26](m0/2026-12-02T080905Z-r1-02.log#L26) |
| `da68c66e51f6` | `c629e78aaec6bbc80c7be9024651af16688a2b3c` | [m3/2026-12-02T194422Z-test_selftest_verdict.log:101](m3/2026-12-02T194422Z-test_selftest_verdict.log#L101) |
| `de558c5c875e` | Outside this main history | [m3/2026-12-03T213239Z-test_flash_erase_keeps_inference_speed.log:70](m3/2026-12-03T213239Z-test_flash_erase_keeps_inference_speed.log#L70) |
| `e34b2990c20f` | Outside this main history | [m0/2026-12-02T090514Z-test_banner.log:68](m0/2026-12-02T090514Z-test_banner.log#L68) |
| `e8cd4b5ff85f` | `2e04bfe726854c356c219e670c5f6ca46972be16` | [m4/2026-12-03T203204Z-test_cpu_stage_timing.log:97](m4/2026-12-03T203204Z-test_cpu_stage_timing.log#L97) |
| `e8e4d6eed030` | `1fb49bf567434cf57dde0369f1fbc0ed2626f156` | [m2/2026-12-02T182833Z-test_peak_ram.log:107](m2/2026-12-02T182833Z-test_peak_ram.log#L107) |
| `eca9dddacad9` | Outside this main history | [m0/2026-12-02T082627Z-test_banner.log:117](m0/2026-12-02T082627Z-test_banner.log#L117) |
| `f6397b06814b-dirty` | Outside this main history | [m3/2026-12-02T195820Z-test_flash_erase_keeps_inference_speed.log:79](m3/2026-12-02T195820Z-test_flash_erase_keeps_inference_speed.log#L79) |
| `ff66b191befb` | Outside this main history | [m1/2026-12-02T125855Z-test_stream_2x.log:9](m1/2026-12-02T125855Z-test_stream_2x.log#L9) |

## Source revisions cited in the documentation

These entries identify main-history source commits that the result pages, the README, the plan and
the review pages cite under their recorded revision, including footprint builds and image comparisons.
Each spelling links to its first use on that page; page names are paths from the repository root.

| Recorded revision | Source commit in this history | Page |
|---|---|---|
| `3243967` | `9346f4cb35f05831bfe4582933f77e164d05ca0d` | [/docs/results/debug-guide/README.md:11](debug-guide/README.md?plain=1#L11) |
| `324396779995` | `9346f4cb35f05831bfe4582933f77e164d05ca0d` | [/docs/results/debug-guide/README.md:11](debug-guide/README.md?plain=1#L11) |
| `6fc098b` | `2a72ce2983a94418c625e06212994024b641bae1` | [/docs/results/footprint.md:10](footprint.md?plain=1#L10) |
| `6fc098b01301` | `2a72ce2983a94418c625e06212994024b641bae1` | [/docs/results/footprint.md:11](footprint.md?plain=1#L11) |
| `3cc1d38` | `762801a5daba18ca7383651c1864e7cad2f89dcd` | [/docs/results/footprint.md:17](footprint.md?plain=1#L17) |
| `4bc8897` | `9f665f313ebc0a6cddb430b3875708fa4e69ecda` | [/docs/results/footprint.md:94](footprint.md?plain=1#L94) |
| `6fc098b` | `2a72ce2983a94418c625e06212994024b641bae1` | [/docs/results/footprint/README.md:8](footprint/README.md?plain=1#L8) |
| `4bc8897` | `9f665f313ebc0a6cddb430b3875708fa4e69ecda` | [/docs/results/footprint/README.md:11](footprint/README.md?plain=1#L11) |
| `6fc098b01301` | `2a72ce2983a94418c625e06212994024b641bae1` | [/docs/results/footprint/README.md:15](footprint/README.md?plain=1#L15) |
| `c2dbf2a7d044` | `4e21797be9d866806a8586ab62b4577633e8661d` | [/docs/results/m0.md:12](m0.md?plain=1#L12) |
| `226d2986ac3f` | `39caf2cd1a03d8ed65bf33fe74918acfe0a397f1` | [/docs/results/m0.md:28](m0.md?plain=1#L28) |
| `6fc098b` | `2a72ce2983a94418c625e06212994024b641bae1` | [/docs/results/m0.md:110](m0.md?plain=1#L110) |
| `55b78b6` | `2f2c6228b53cc7a80167b500ec720a8edcb73afd` | [/docs/results/m0.md:170](m0.md?plain=1#L170) |
| `55b78b666753` | `2f2c6228b53cc7a80167b500ec720a8edcb73afd` | [/docs/results/m0.md:181](m0.md?plain=1#L181) |
| `9c2e26b` | `fe76bd06b87d5e24ff3c5fc1aa13d96ff99702e4` | [/docs/results/m1.md:13](m1.md?plain=1#L13) |
| `9c2e26b44cbe` | `fe76bd06b87d5e24ff3c5fc1aa13d96ff99702e4` | [/docs/results/m1.md:19](m1.md?plain=1#L19) |
| `3cc1d38e6d42` | `762801a5daba18ca7383651c1864e7cad2f89dcd` | [/docs/results/m2.md:7](m2.md?plain=1#L7) |
| `e8e4d6eed030` | `1fb49bf567434cf57dde0369f1fbc0ed2626f156` | [/docs/results/m2.md:8](m2.md?plain=1#L8) |
| `555ed24` | `9ce0e2c8a312790885adf8968da1e125fb2dae96` | [/docs/results/m2.md:9](m2.md?plain=1#L9) |
| `d178f50ee852` | `cc71ab5ed68dedb54716495a736c07b308bd892d` | [/docs/results/m2.md:10](m2.md?plain=1#L10) |
| `317769be6891` | `8dbf476897c717f9471b4c468f20021234d71172` | [/docs/results/m2.md:38](m2.md?plain=1#L38) |
| `e8e4d6e` | `1fb49bf567434cf57dde0369f1fbc0ed2626f156` | [/docs/results/m2.md:42](m2.md?plain=1#L42) |
| `317769b` | `8dbf476897c717f9471b4c468f20021234d71172` | [/docs/results/m2.md:101](m2.md?plain=1#L101) |
| `dce5e72` | `d201b653fbbf901dfb6bfa2d55a615f0ab0290cf` | [/docs/results/m3.md:15](m3.md?plain=1#L15) |
| `da68c66e51f6` | `c629e78aaec6bbc80c7be9024651af16688a2b3c` | [/docs/results/m3.md:51](m3.md?plain=1#L51) |
| `df08510` | `2bda1f37dbe626d709beca44d3787a15bde84f90` | [/docs/results/m3.md:69](m3.md?plain=1#L69) |
| `5fc65fc` | `258f0636d5b2bb3e04c61e393b00e5ddd690ffb4` | [/docs/results/m3.md:70](m3.md?plain=1#L70) |
| `112503f` | `1bca3e45dc41a787fd422281c86b0d9a78dee15f` | [/docs/results/m3.md:70](m3.md?plain=1#L70) |
| `468829c` | `bf9c5e79263fe0df38558ea46d58628badcf2173` | [/docs/results/m3.md:71](m3.md?plain=1#L71) |
| `dce5e72` | `d201b653fbbf901dfb6bfa2d55a615f0ab0290cf` | [/docs/results/m3/README.md:17](m3/README.md?plain=1#L17) |
| `9ef9c69ff5c6` | `f37a89d181d38cafad56c3fb478fd4149688945f` | [/docs/results/m4.md:13](m4.md?plain=1#L13) |
| `e8cd4b5ff85f` | `2e04bfe726854c356c219e670c5f6ca46972be16` | [/docs/results/m4.md:65](m4.md?plain=1#L65) |
| `9ef9c69` | `f37a89d181d38cafad56c3fb478fd4149688945f` | [/docs/results/m4.md:74](m4.md?plain=1#L74) |
| `3cc1d38e6d42` | `762801a5daba18ca7383651c1864e7cad2f89dcd` | [/docs/results/m4.md:110](m4.md?plain=1#L110) |
| `9ef9c69ff5c6` | `f37a89d181d38cafad56c3fb478fd4149688945f` | [/docs/results/m4/README.md:8](m4/README.md?plain=1#L8) |
| `e8cd4b5ff85f` | `2e04bfe726854c356c219e670c5f6ca46972be16` | [/docs/results/m4/README.md:12](m4/README.md?plain=1#L12) |
| `9ef9c69` | `f37a89d181d38cafad56c3fb478fd4149688945f` | [/README.md:77](../../README.md?plain=1#L77) |
| `3cc1d38` | `762801a5daba18ca7383651c1864e7cad2f89dcd` | [/docs/plan.md:597](../plan.md?plain=1#L597) |
| `dce5e72` | `d201b653fbbf901dfb6bfa2d55a615f0ab0290cf` | [/docs/plan.md:644](../plan.md?plain=1#L644) |
| `9ef9c69` | `f37a89d181d38cafad56c3fb478fd4149688945f` | [/docs/plan.md:663](../plan.md?plain=1#L663) |
| `e8cd4b5` | `2e04bfe726854c356c219e670c5f6ca46972be16` | [/docs/plan.md:667](../plan.md?plain=1#L667) |
| `9ef9c69` | `f37a89d181d38cafad56c3fb478fd4149688945f` | [/docs/review/h2.md:13](../review/h2.md?plain=1#L13) |
| `c2dbf2a` | `4e21797be9d866806a8586ab62b4577633e8661d` | [/docs/review/h2.md:16](../review/h2.md?plain=1#L16) |
| `9c2e26b` | `fe76bd06b87d5e24ff3c5fc1aa13d96ff99702e4` | [/docs/review/h2.md:16](../review/h2.md?plain=1#L16) |
| `3cc1d38` | `762801a5daba18ca7383651c1864e7cad2f89dcd` | [/docs/review/h2.md:16](../review/h2.md?plain=1#L16) |
| `dce5e72` | `d201b653fbbf901dfb6bfa2d55a615f0ab0290cf` | [/docs/review/h2.md:17](../review/h2.md?plain=1#L17) |
| `6fc098b` | `2a72ce2983a94418c625e06212994024b641bae1` | [/docs/review/h2.md:18](../review/h2.md?plain=1#L18) |
| `55b78b666753` | `2f2c6228b53cc7a80167b500ec720a8edcb73afd` | [/docs/review/h2.md:16](../review/h2.md?plain=1#L16) |
| `be2cb6732e04` | `9623a74d0c3b571857aab84f50da6f4936daabca` | [/docs/review/refactor-review.md:159](../review/refactor-review.md?plain=1#L159) |
| `d1b8e3ddfb01` | `3e5acee24637b033b7e10431c0b4946d201e22fa` | [/docs/review/refactor-review.md:159](../review/refactor-review.md?plain=1#L159) |


## December 5 CPU and Neutron image revisions

The new board banners use the source revisions in this history directly. Earlier firmware can print during
programming. Use the post-reset banner for each timed capture.

- `5804e5941ec0` was built from `5804e5941ec045bd24d32c47ac008bddbbfdc5a9`. [Board banner](m4/2026-12-05T043720Z-test_cpu_stage_timing.log#L95)
- `5804e5941ec0-dirty` was built from `5804e5941ec045bd24d32c47ac008bddbbfdc5a9` with local changes at flash time. [Board banner](m4/2026-12-05T043720Z-test_cpu_vs_npu.log#L369)
- `5debb1c1e93a` was built from `5debb1c1e93aa80b65a7c46a89569eaa4cb535c0`. [Board banner](m4/2026-12-05T044125Z-test_cpu_stage_timing.log#L94)

## December 5 USB1 CDC image

- The stream build printed `68f92db8a379` from commit `68f92db8a379faac5b055cdc669dff31ff12a71c`. The unpaced throughput test and the paced input tests used separate boots of that image. [Post-reset banner](m0/2026-12-05T051943Z-cdc-console.log#L26)

- The debugger checks used the USB1 stream build `4d34d7612379` from commit `4d34d7612379cd9c95128511c03bbda1400d8ef2`. Both pyOCD connections were checked on the same boot. [Stream image banner](debug-guide/10c-cdc-console.log#L2)
