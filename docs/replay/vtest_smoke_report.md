# Replay report: vtest.avi

Generated 2026-11-13T11:48:58.470555+00:00

## Settings

- source: `/home/user/clips/vtest.avi`
- detector: `yolo`
- model: `yolo26n.pt`
- device: `cpu`
- imgsz: `640`
- confidence: `0.25`
- fps: `from container`
- confirmation_seconds: `2.0`
- exit_confirmation_seconds: `1.0`
- wall_clock_seconds: `57.15`
- python: `3.11.2`
- platform: `Linux-6.1.158+-x86_64-with-glibc2.36`
- ultralytics: `8.4.200`

## Timing

Frames processed: 795

| Stage | mean ms | p50 ms | p95 ms | max ms |
|---|---|---|---|---|
| Detection | 68.97 | 68.77 | 78.59 | 2436.58 |
| Track + zone rules + persistence | 1.88 | 1.12 | 5.02 | 7.65 |

## Incidents

| Incident | Zone | Actor | Track | Final state | Confirmed | Review |
|---|---|---|---|---|---|---|
| `inc_b63c86ff946f43feaa5a539cf74cab0f` | vtest-walkway | — | 2 | ended | False | new |
| `inc_6eb797cb356b4cd58d89734343c4d7b3` | vtest-walkway | — | 9 | ended | False | new |
| `inc_f0d73ab42e2f4dc28257e01c68144cd6` | vtest-walkway | — | 10 | ended | False | new |
| `inc_690c0afc2fe84955a6cfd2090ab45bd9` | vtest-walkway | — | 11 | ended | False | new |
| `inc_4084b451bcc34440a6f42884d7324e04` | vtest-walkway | — | 3 | ended | True | new |
| `inc_17fa8d60ec2e4f5fad37f2b892e4fc13` | vtest-walkway | — | 17 | ended | False | new |
| `inc_1f064355d7b244288310a0abfb9eb0e6` | vtest-walkway | — | 15 | ended | False | new |
| `inc_c0f7b38f6a414908ab1dd23ab54d0ff3` | vtest-walkway | — | 18 | ended | False | new |
| `inc_41f595b0ecb64091a70437d553153750` | vtest-walkway | — | 19 | ended | False | new |
| `inc_87b793c79a7147d99e093df10c9e0340` | vtest-walkway | — | 21 | ended | True | new |
| `inc_7249dd2fb36446a782ec7f0f6b44c97a` | vtest-walkway | — | 7 | ended | False | new |
| `inc_06bb84a79b124be9a9cc4c1437244409` | vtest-walkway | — | 24 | ended | False | new |
| `inc_c57644acae064634ad6ea4fee77a7f47` | vtest-walkway | — | 25 | ended | False | new |
| `inc_a23f7a382309419aa80be8699410bc54` | vtest-walkway | — | 33 | ended | False | new |
| `inc_7b63576f6ae94e6487d93bef56dc812e` | vtest-walkway | — | 29 | ended | False | new |
| `inc_dbc66b3ba842425a99aef8387e247e05` | vtest-walkway | — | 39 | ended | True | new |
| `inc_ab411b3301ae4ca8b1dbe9f989898aa6` | vtest-walkway | — | 49 | ended | False | new |
| `inc_67e403b3f6b0477d9b82b9f36acaf477` | vtest-walkway | — | 50 | ended | False | new |
| `inc_62b563b86c934120bcb6efbee3364d2e` | vtest-walkway | — | 52 | ended | True | new |
| `inc_4a67888ce17b47348b29dbea3afd1041` | vtest-walkway | — | 53 | ended | False | new |
| `inc_c90cdbb170d448f2906f85b6436deb86` | vtest-walkway | — | 54 | ended | False | new |
| `inc_d192fcb1b6794ecb9acc72e4badd24a4` | vtest-walkway | — | 58 | ended | False | new |
| `inc_8c78950059f74748b17e61cfce749d1b` | vtest-walkway | — | 59 | ended | True | new |
| `inc_87b114c7ca3a4f63834141747ad3820b` | vtest-walkway | — | 43 | ended | True | new |
| `inc_723df0e633584184969647c18716b4c5` | vtest-walkway | — | 60 | ended | False | new |
| `inc_e354cc101a0943faa2723675aeb25625` | vtest-walkway | — | 61 | ended | True | new |
| `inc_dada3840eb46419f9e45823cabe4e2af` | vtest-walkway | — | 62 | ended | False | new |
| `inc_9493d32b26954dc6a72355c64edc4066` | vtest-walkway | — | 63 | ended | False | new |
| `inc_bcbf4172d9424e7290733c17f20de2db` | vtest-walkway | — | 65 | ended | False | new |
| `inc_3b9818a82f9e4bc28673e8dcad7c3b03` | vtest-walkway | — | 66 | ended | False | new |
| `inc_5a3b517d1e8f4996910e354a329dc3ff` | vtest-walkway | — | 67 | ended | True | new |
| `inc_514226381c75416aab1aad21482c0f2e` | vtest-walkway | — | 68 | ended | False | new |
| `inc_63418c17f8104159b80fcee1313ca4f5` | vtest-walkway | — | 69 | ended | False | new |
| `inc_b527eff399fe45549e432d4be282a3c2` | vtest-walkway | — | 70 | ended | False | new |
| `inc_7cbe36a62b934d6db1e6197a6777cb19` | vtest-walkway | — | 71 | ended | True | new |
| `inc_d437d1e04ee04e7e8b57dec7142bb5f7` | vtest-walkway | — | 73 | ended | False | new |
| `inc_624c112ba408459ea00c38adc318ba96` | vtest-walkway | — | 76 | ended | False | new |
| `inc_dd55d2282dce4ec9983dd180c44f7f45` | vtest-walkway | — | 83 | ended | True | new |
| `inc_bd3838e585e748e28cf5699cc0661dc4` | vtest-walkway | — | 85 | ended | False | new |
| `inc_5475a459c44748e1b00fa207ae8edef5` | vtest-walkway | — | 101 | ended | False | new |
| `inc_3c17a2d675eb4c929753bc7be133a65e` | vtest-walkway | — | 102 | ended | True | new |
| `inc_e39835f0bee84537b71f296cb700a71b` | vtest-walkway | — | 111 | ended | False | new |
| `inc_994ce8f514b844dc804ae4b49f5ab9c4` | vtest-walkway | — | 112 | ended | False | new |
| `inc_7f35233a3ead45048f87dce69878965e` | vtest-walkway | — | 107 | ended | False | new |
| `inc_11996d7f215e4583a2eb35ac73bc9cdd` | vtest-walkway | — | 120 | ended | False | new |
| `inc_3e803d0d96df48c8b5ddc142c41a94f4` | vtest-walkway | — | 122 | ended | True | new |
| `inc_20b739524cf448a79ee361c532ce459c` | vtest-walkway | — | 116 | ended | True | new |
| `inc_cd0756cfea08484caed6d9f585858ef4` | vtest-walkway | — | 121 | ended | True | new |
| `inc_76c9cab38d1f4580966855d97e8ad33d` | vtest-walkway | — | 124 | ended | True | new |
| `inc_434b83df3ced454ebf64a5844042f8a7` | vtest-walkway | — | 125 | ended | False | new |
| `inc_661fbeee4bb34660bb4f8d48d4218909` | vtest-walkway | — | 126 | ended | True | new |
| `inc_4e355bc2d8e646aba181ccd0c58aaf2f` | vtest-walkway | — | 132 | ended | False | new |
| `inc_5d16b6164cf746298e0e1e18900416a6` | vtest-walkway | — | 130 | ended | False | new |
| `inc_71117dd0f65647acbed6fdb8fafac4e3` | vtest-walkway | — | 134 | ended | False | new |
| `inc_dcd9b4421d8040a49b8e71e912a56df5` | vtest-walkway | — | 135 | ended | False | new |
| `inc_d5ff4ead6c4d4b97831964c3c394920e` | vtest-walkway | — | 136 | ended | False | new |
| `inc_d160cbb459014737ab6f35186e661c4c` | vtest-walkway | — | 137 | ended | False | new |
| `inc_e7395ad64e1949ef873bbe2855fbfc07` | vtest-walkway | — | 138 | ended | False | new |
| `inc_910568c8a0fc459780823e58816ff24b` | vtest-walkway | — | 139 | ended | True | new |
| `inc_6ffb34540579464a8a212dc7925c9b4f` | vtest-walkway | — | 142 | ended | False | new |
| `inc_2caae86913274d98a069327154907b6b` | vtest-walkway | — | 144 | ended | False | new |
| `inc_cc7d477f7b6d470297b99598cfa55bea` | vtest-walkway | — | 149 | ended | False | new |
| `inc_28abb3e13bdf46208daba8250a3b933b` | vtest-walkway | — | 151 | pending_clearance | True | new |
| `inc_5ae001ca2af145bdb1587391f2c47e57` | vtest-walkway | — | 153 | ended | False | new |
| `inc_57b159a071144dff84f0c9809c970669` | vtest-walkway | — | 154 | ended | False | new |
| `inc_93cca88c453d49a1b6b17283d53c2d4c` | vtest-walkway | — | 155 | ended | False | new |
| `inc_99e6d038fd3d423e997277ac4140a31f` | vtest-walkway | — | 156 | ended | False | new |
| `inc_619d749c22114fc188ca8c3d29038d3b` | vtest-walkway | — | 158 | active | True | new |
| `inc_3ed0e84eebcb4369833f7df4bf009317` | vtest-walkway | — | 160 | pending_confirmation | False | new |

## Zone events

| Frame | t (s) | Actor | Track | Zone | Condition |
|---|---|---|---|---|---|
| 13 | 1.3 | — | 2 | vtest-walkway | pending_confirmation |
| 17 | 1.7 | — | 9 | vtest-walkway | pending_confirmation |
| 21 | 2.1 | — | 10 | vtest-walkway | pending_confirmation |
| 22 | 2.2 | — | 11 | vtest-walkway | pending_confirmation |
| 27 | 2.7 | — | 2 | vtest-walkway | pending_clearance |
| 28 | 2.8 | — | 11 | vtest-walkway | pending_clearance |
| 30 | 3.0 | — | 9 | vtest-walkway | pending_clearance |
| 33 | 3.3 | — | 10 | vtest-walkway | pending_clearance |
| 35 | 3.5 | — | 3 | vtest-walkway | pending_confirmation |
| 37 | 3.7 | — | 2 | vtest-walkway | ended |
| 38 | 3.8 | — | 11 | vtest-walkway | ended |
| 40 | 4.0 | — | 9 | vtest-walkway | ended |
| 43 | 4.3 | — | 10 | vtest-walkway | ended |
| 44 | 4.4 | — | 17 | vtest-walkway | pending_confirmation |
| 45 | 4.5 | — | 15 | vtest-walkway | pending_confirmation |
| 52 | 5.2 | — | 18 | vtest-walkway | pending_confirmation |
| 55 | 5.5 | — | 3 | vtest-walkway | active |
| 55 | 5.5 | — | 19 | vtest-walkway | pending_confirmation |
| 56 | 5.6 | — | 17 | vtest-walkway | pending_clearance |
| 60 | 6.0 | — | 21 | vtest-walkway | pending_confirmation |
| 62 | 6.2 | — | 15 | vtest-walkway | pending_clearance |
| 63 | 6.3 | — | 3 | vtest-walkway | pending_clearance |
| 64 | 6.4 | — | 3 | vtest-walkway | pending_confirmation |
| 64 | 6.4 | — | 18 | vtest-walkway | pending_clearance |
| 66 | 6.6 | — | 17 | vtest-walkway | ended |
| 68 | 6.8 | — | 19 | vtest-walkway | pending_clearance |
| 70 | 7.0 | — | 3 | vtest-walkway | pending_clearance |
| 72 | 7.2 | — | 15 | vtest-walkway | ended |
| 73 | 7.3 | — | 3 | vtest-walkway | pending_confirmation |
| 74 | 7.4 | — | 3 | vtest-walkway | pending_clearance |
| 74 | 7.4 | — | 18 | vtest-walkway | ended |
| 75 | 7.5 | — | 3 | vtest-walkway | pending_confirmation |
| 76 | 7.6 | — | 3 | vtest-walkway | pending_clearance |
| 78 | 7.8 | — | 19 | vtest-walkway | ended |
| 79 | 7.9 | — | 3 | vtest-walkway | pending_confirmation |
| 79 | 7.9 | — | 7 | vtest-walkway | pending_confirmation |
| 80 | 8.0 | — | 21 | vtest-walkway | active |
| 88 | 8.8 | — | 7 | vtest-walkway | pending_clearance |
| 90 | 9.0 | — | 21 | vtest-walkway | pending_clearance |
| 98 | 9.8 | — | 7 | vtest-walkway | ended |
| 99 | 9.9 | — | 3 | vtest-walkway | active |
| 100 | 10.0 | — | 21 | vtest-walkway | ended |
| 103 | 10.3 | — | 3 | vtest-walkway | pending_clearance |
| 103 | 10.3 | — | 24 | vtest-walkway | pending_confirmation |
| 106 | 10.6 | — | 25 | vtest-walkway | pending_confirmation |
| 113 | 11.3 | — | 3 | vtest-walkway | ended |
| 115 | 11.5 | — | 24 | vtest-walkway | pending_clearance |
| 118 | 11.8 | — | 25 | vtest-walkway | pending_clearance |
| 125 | 12.5 | — | 24 | vtest-walkway | ended |
| 128 | 12.8 | — | 25 | vtest-walkway | ended |
| 138 | 13.8 | — | 33 | vtest-walkway | pending_confirmation |
| 149 | 14.9 | — | 29 | vtest-walkway | pending_confirmation |
| 151 | 15.1 | — | 33 | vtest-walkway | pending_clearance |
| 155 | 15.5 | — | 39 | vtest-walkway | pending_confirmation |
| 161 | 16.1 | — | 29 | vtest-walkway | pending_clearance |
| 161 | 16.1 | — | 33 | vtest-walkway | ended |
| 171 | 17.1 | — | 29 | vtest-walkway | ended |
| 175 | 17.5 | — | 39 | vtest-walkway | active |
| 191 | 19.1 | — | 39 | vtest-walkway | pending_clearance |
| 201 | 20.1 | — | 39 | vtest-walkway | ended |
| 205 | 20.5 | — | 49 | vtest-walkway | pending_confirmation |
| 206 | 20.6 | — | 50 | vtest-walkway | pending_confirmation |
| 213 | 21.3 | — | 52 | vtest-walkway | pending_confirmation |
| 214 | 21.4 | — | 49 | vtest-walkway | pending_clearance |
| 217 | 21.7 | — | 53 | vtest-walkway | pending_confirmation |
| 222 | 22.2 | — | 50 | vtest-walkway | pending_clearance |
| 224 | 22.4 | — | 49 | vtest-walkway | ended |
| 229 | 22.9 | — | 53 | vtest-walkway | pending_clearance |
| 232 | 23.2 | — | 50 | vtest-walkway | ended |
| 233 | 23.3 | — | 52 | vtest-walkway | active |
| 239 | 23.9 | — | 53 | vtest-walkway | ended |
| 265 | 26.5 | — | 54 | vtest-walkway | pending_confirmation |
| 267 | 26.7 | — | 52 | vtest-walkway | pending_clearance |
| 270 | 27.0 | — | 58 | vtest-walkway | pending_confirmation |
| 273 | 27.3 | — | 59 | vtest-walkway | pending_confirmation |
| 277 | 27.7 | — | 52 | vtest-walkway | ended |
| 281 | 28.1 | — | 54 | vtest-walkway | pending_clearance |
| 282 | 28.2 | — | 43 | vtest-walkway | pending_confirmation |
| 282 | 28.2 | — | 58 | vtest-walkway | pending_clearance |
| 291 | 29.1 | — | 54 | vtest-walkway | ended |
| 292 | 29.2 | — | 58 | vtest-walkway | ended |
| 293 | 29.3 | — | 59 | vtest-walkway | active |
| 296 | 29.6 | — | 60 | vtest-walkway | pending_confirmation |
| 302 | 30.2 | — | 43 | vtest-walkway | active |
| 305 | 30.5 | — | 61 | vtest-walkway | pending_confirmation |
| 305 | 30.5 | — | 59 | vtest-walkway | pending_clearance |
| 311 | 31.1 | — | 62 | vtest-walkway | pending_confirmation |
| 314 | 31.4 | — | 63 | vtest-walkway | pending_confirmation |
| 315 | 31.5 | — | 65 | vtest-walkway | pending_confirmation |
| 315 | 31.5 | — | 59 | vtest-walkway | ended |
| 315 | 31.5 | — | 60 | vtest-walkway | pending_clearance |
| 319 | 31.9 | — | 66 | vtest-walkway | pending_confirmation |
| 325 | 32.5 | — | 61 | vtest-walkway | active |
| 325 | 32.5 | — | 60 | vtest-walkway | ended |
| 326 | 32.6 | — | 66 | vtest-walkway | pending_clearance |
| 326 | 32.6 | — | 62 | vtest-walkway | pending_clearance |
| 326 | 32.6 | — | 63 | vtest-walkway | pending_clearance |
| 329 | 32.9 | — | 43 | vtest-walkway | pending_clearance |
| 334 | 33.4 | — | 65 | vtest-walkway | pending_clearance |
| 336 | 33.6 | — | 66 | vtest-walkway | ended |
| 336 | 33.6 | — | 62 | vtest-walkway | ended |
| 336 | 33.6 | — | 63 | vtest-walkway | ended |
| 339 | 33.9 | — | 43 | vtest-walkway | ended |
| 341 | 34.1 | — | 67 | vtest-walkway | pending_confirmation |
| 341 | 34.1 | — | 68 | vtest-walkway | pending_confirmation |
| 342 | 34.2 | — | 68 | vtest-walkway | pending_clearance |
| 344 | 34.4 | — | 65 | vtest-walkway | ended |
| 345 | 34.5 | — | 69 | vtest-walkway | pending_confirmation |
| 351 | 35.1 | — | 70 | vtest-walkway | pending_confirmation |
| 352 | 35.2 | — | 68 | vtest-walkway | ended |
| 352 | 35.2 | — | 61 | vtest-walkway | pending_clearance |
| 353 | 35.3 | — | 71 | vtest-walkway | pending_confirmation |
| 358 | 35.8 | — | 73 | vtest-walkway | pending_confirmation |
| 361 | 36.1 | — | 67 | vtest-walkway | active |
| 361 | 36.1 | — | 69 | vtest-walkway | pending_clearance |
| 362 | 36.2 | — | 61 | vtest-walkway | ended |
| 363 | 36.3 | — | 73 | vtest-walkway | pending_clearance |
| 363 | 36.3 | — | 67 | vtest-walkway | pending_clearance |
| 363 | 36.3 | — | 70 | vtest-walkway | pending_clearance |
| 371 | 37.1 | — | 69 | vtest-walkway | ended |
| 373 | 37.3 | — | 71 | vtest-walkway | active |
| 373 | 37.3 | — | 73 | vtest-walkway | ended |
| 373 | 37.3 | — | 67 | vtest-walkway | ended |
| 373 | 37.3 | — | 70 | vtest-walkway | ended |
| 387 | 38.7 | — | 71 | vtest-walkway | pending_clearance |
| 389 | 38.9 | — | 76 | vtest-walkway | pending_confirmation |
| 397 | 39.7 | — | 71 | vtest-walkway | ended |
| 401 | 40.1 | — | 76 | vtest-walkway | pending_clearance |
| 411 | 41.1 | — | 76 | vtest-walkway | ended |
| 509 | 50.9 | — | 83 | vtest-walkway | pending_confirmation |
| 529 | 52.9 | — | 83 | vtest-walkway | active |
| 544 | 54.4 | — | 85 | vtest-walkway | pending_confirmation |
| 544 | 54.4 | — | 101 | vtest-walkway | pending_confirmation |
| 547 | 54.7 | — | 83 | vtest-walkway | pending_clearance |
| 553 | 55.3 | — | 102 | vtest-walkway | pending_confirmation |
| 556 | 55.6 | — | 101 | vtest-walkway | pending_clearance |
| 556 | 55.6 | — | 85 | vtest-walkway | pending_clearance |
| 557 | 55.7 | — | 83 | vtest-walkway | ended |
| 566 | 56.6 | — | 101 | vtest-walkway | ended |
| 566 | 56.6 | — | 85 | vtest-walkway | ended |
| 573 | 57.3 | — | 102 | vtest-walkway | active |
| 580 | 58.0 | — | 111 | vtest-walkway | pending_confirmation |
| 583 | 58.3 | — | 112 | vtest-walkway | pending_confirmation |
| 593 | 59.3 | — | 111 | vtest-walkway | pending_clearance |
| 596 | 59.6 | — | 112 | vtest-walkway | pending_clearance |
| 603 | 60.3 | — | 111 | vtest-walkway | ended |
| 606 | 60.6 | — | 112 | vtest-walkway | ended |
| 614 | 61.4 | — | 102 | vtest-walkway | pending_clearance |
| 621 | 62.1 | — | 107 | vtest-walkway | pending_confirmation |
| 624 | 62.4 | — | 102 | vtest-walkway | ended |
| 626 | 62.6 | — | 120 | vtest-walkway | pending_confirmation |
| 631 | 63.1 | — | 122 | vtest-walkway | pending_confirmation |
| 633 | 63.3 | — | 116 | vtest-walkway | pending_confirmation |
| 638 | 63.8 | — | 107 | vtest-walkway | pending_clearance |
| 639 | 63.9 | — | 120 | vtest-walkway | pending_clearance |
| 648 | 64.8 | — | 107 | vtest-walkway | ended |
| 649 | 64.9 | — | 121 | vtest-walkway | pending_confirmation |
| 649 | 64.9 | — | 120 | vtest-walkway | ended |
| 652 | 65.2 | — | 122 | vtest-walkway | active |
| 653 | 65.3 | — | 116 | vtest-walkway | active |
| 661 | 66.1 | — | 124 | vtest-walkway | pending_confirmation |
| 669 | 66.9 | — | 121 | vtest-walkway | active |
| 670 | 67.0 | — | 125 | vtest-walkway | pending_confirmation |
| 670 | 67.0 | — | 116 | vtest-walkway | pending_clearance |
| 673 | 67.3 | — | 126 | vtest-walkway | pending_confirmation |
| 680 | 68.0 | — | 116 | vtest-walkway | ended |
| 681 | 68.1 | — | 124 | vtest-walkway | active |
| 681 | 68.1 | — | 122 | vtest-walkway | pending_clearance |
| 682 | 68.2 | — | 125 | vtest-walkway | pending_clearance |
| 688 | 68.8 | — | 132 | vtest-walkway | pending_confirmation |
| 690 | 69.0 | — | 130 | vtest-walkway | pending_confirmation |
| 690 | 69.0 | — | 134 | vtest-walkway | pending_confirmation |
| 690 | 69.0 | — | 135 | vtest-walkway | pending_confirmation |
| 691 | 69.1 | — | 122 | vtest-walkway | ended |
| 692 | 69.2 | — | 136 | vtest-walkway | pending_confirmation |
| 692 | 69.2 | — | 125 | vtest-walkway | ended |
| 693 | 69.3 | — | 126 | vtest-walkway | active |
| 695 | 69.5 | — | 137 | vtest-walkway | pending_confirmation |
| 696 | 69.6 | — | 134 | vtest-walkway | pending_clearance |
| 696 | 69.6 | — | 124 | vtest-walkway | pending_clearance |
| 698 | 69.8 | — | 138 | vtest-walkway | pending_confirmation |
| 701 | 70.1 | — | 132 | vtest-walkway | pending_clearance |
| 702 | 70.2 | — | 121 | vtest-walkway | pending_clearance |
| 702 | 70.2 | — | 130 | vtest-walkway | pending_clearance |
| 702 | 70.2 | — | 135 | vtest-walkway | pending_clearance |
| 703 | 70.3 | — | 138 | vtest-walkway | pending_clearance |
| 704 | 70.4 | — | 139 | vtest-walkway | pending_confirmation |
| 704 | 70.4 | — | 136 | vtest-walkway | pending_clearance |
| 706 | 70.6 | — | 134 | vtest-walkway | ended |
| 706 | 70.6 | — | 124 | vtest-walkway | ended |
| 708 | 70.8 | — | 137 | vtest-walkway | pending_clearance |
| 711 | 71.1 | — | 132 | vtest-walkway | ended |
| 712 | 71.2 | — | 121 | vtest-walkway | ended |
| 712 | 71.2 | — | 130 | vtest-walkway | ended |
| 712 | 71.2 | — | 135 | vtest-walkway | ended |
| 713 | 71.3 | — | 138 | vtest-walkway | ended |
| 714 | 71.4 | — | 136 | vtest-walkway | ended |
| 715 | 71.5 | — | 142 | vtest-walkway | pending_confirmation |
| 718 | 71.8 | — | 126 | vtest-walkway | pending_clearance |
| 718 | 71.8 | — | 137 | vtest-walkway | ended |
| 720 | 72.0 | — | 142 | vtest-walkway | pending_clearance |
| 724 | 72.4 | — | 139 | vtest-walkway | active |
| 727 | 72.7 | — | 144 | vtest-walkway | pending_confirmation |
| 728 | 72.8 | — | 126 | vtest-walkway | ended |
| 730 | 73.0 | — | 142 | vtest-walkway | ended |
| 731 | 73.1 | — | 144 | vtest-walkway | pending_clearance |
| 735 | 73.5 | — | 139 | vtest-walkway | pending_clearance |
| 741 | 74.1 | — | 144 | vtest-walkway | ended |
| 745 | 74.5 | — | 139 | vtest-walkway | ended |
| 747 | 74.7 | — | 149 | vtest-walkway | pending_confirmation |
| 751 | 75.1 | — | 151 | vtest-walkway | pending_confirmation |
| 759 | 75.9 | — | 149 | vtest-walkway | pending_clearance |
| 761 | 76.1 | — | 153 | vtest-walkway | pending_confirmation |
| 761 | 76.1 | — | 154 | vtest-walkway | pending_confirmation |
| 761 | 76.1 | — | 155 | vtest-walkway | pending_confirmation |
| 764 | 76.4 | — | 154 | vtest-walkway | pending_clearance |
| 766 | 76.6 | — | 156 | vtest-walkway | pending_confirmation |
| 767 | 76.7 | — | 154 | vtest-walkway | pending_confirmation |
| 769 | 76.9 | — | 149 | vtest-walkway | ended |
| 770 | 77.0 | — | 158 | vtest-walkway | pending_confirmation |
| 771 | 77.1 | — | 151 | vtest-walkway | active |
| 773 | 77.3 | — | 155 | vtest-walkway | pending_clearance |
| 776 | 77.6 | — | 153 | vtest-walkway | pending_clearance |
| 778 | 77.8 | — | 156 | vtest-walkway | pending_clearance |
| 780 | 78.0 | — | 154 | vtest-walkway | pending_clearance |
| 781 | 78.1 | — | 160 | vtest-walkway | pending_confirmation |
| 783 | 78.3 | — | 155 | vtest-walkway | ended |
| 786 | 78.6 | — | 153 | vtest-walkway | ended |
| 788 | 78.8 | — | 156 | vtest-walkway | ended |
| 790 | 79.0 | — | 158 | vtest-walkway | active |
| 790 | 79.0 | — | 151 | vtest-walkway | pending_clearance |
| 790 | 79.0 | — | 154 | vtest-walkway | ended |
