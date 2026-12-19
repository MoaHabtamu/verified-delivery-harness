# Results

Computed directly from `ledger/stages.jsonl`, `ledger/releases.jsonl`, `ledger/routing_changes.jsonl`, and `deliveries/*.jsonl`.

## Totals

- **Stage runs recorded:** 59
- **Accepted releases:** 6
- **Total build tokens:** 1,474,342 input / 315,687 output
- **Total build/stage cost (USD):** $8.565573
- **Total build/stage time (s):** 4872.37s
- **Total deliveries served:** 374. Each is counted once however often it was tried; 13 repeats answered from memory are left out, and 49 are events (an approval decided, a refund settled).
- **Total delivery model cost (USD):** $0.000526
- **Avg cost per delivery (USD):** $0.000001

## Cost and Time per Stage

| Stage | Runs | Input Tokens | Output Tokens | Total Cost (USD) | Avg Cost (USD) | Total Time (s) | Avg Time (s) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `analyse` | 6 | 19,027 | 3,590 | $0.083464 | $0.013911 | 46.72 | 7.79 |
| `deploy` | 6 | 0 | 0 | $0.000000 | $0.000000 | 113.96 | 18.99 |
| `discover` | 6 | 117,692 | 22,001 | $0.514223 | $0.085704 | 1352.38 | 225.40 |
| `evaluate` | 17 | 0 | 0 | $0.000000 | $0.000000 | 242.10 | 14.24 |
| `examine` | 10 | 424,665 | 108,593 | $3.870520 | $0.387052 | 909.97 | 91.00 |
| `implement` | 13 | 912,958 | 181,503 | $4.097365 | $0.315182 | 2146.52 | 165.12 |
| `practice` | 1 | 0 | 0 | $0.000000 | $0.000000 | 60.72 | 60.72 |

## Cost and Time per Accepted Release / Change

| Product | Version | Order ID | Commit SHA | Stages | Cost (USD) | Time (s) |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: |
| `halden-trail-0cb6fd` | `v1` | `halden-order-1` | `bebe22c1eb9d` | 6 | $0.000000 | 263.81 |
| `halden-trail-0cb6fd` | `v2` | `halden-change-1` | `9e5a6346eef7` | 6 | $0.000000 | 159.10 |
| `halden-trail-766ba5` | `v1` | `halden-order-1` | `a0785412ae83` | 6 | $0.000000 | 370.49 |
| `halden-trail-766ba5` | `v2` | `halden-change-1` | `ede3b544a608` | 6 | $0.000000 | 74.16 |
| `larkspur-pantry-0f1e14` | `v1` | `larkspur-order-1` | `104099f582f8` | 20 | $4.400391 | 2056.21 |
| `larkspur-pantry-f3fb22` | `v1` | `larkspur-order-1` | `50a221c8ffe3` | 15 | $4.165182 | 1948.60 |

## Deliveries Summary (with Cost per Delivery)

| Run ID | Product | Deliveries | Handled | Deferred | Rejected | Errors | Avg Latency (ms) | Replays Cached | Total Cost (USD) | Cost / Delivery (USD) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `01a27fc8-3000-74e9-9a09-2acae14e2976` | `halden-trail-0cb6fd` | 71 | 51 | 20 | 0 | 0 | 16554.8 | 7 | $0.000000 | $0.000000 |
| `01a28000-bc76-7294-9758-49b255b10de6` | `halden-trail-766ba5` | 72 | 52 | 20 | 0 | 0 | 13792.5 | 6 | $0.000000 | $0.000000 |
| `01a28eb2-5938-7084-b4cd-d7a07dc92e93` | `larkspur-pantry-0f1e14` | 138 | 0 | 138 | 0 | 0 | 14665.1 | 0 | $0.000000 | $0.000000 |
| `01a28f00-3648-7003-868d-e6f51d4d7eeb` | `larkspur-pantry-f3fb22` | 93 | 0 | 93 | 0 | 0 | 179226.2 | 0 | $0.000526 | $0.000006 |

Three times of the interim runs are too short: the build used then left out the time a delivery waited for a change to go live. Measured at the relay (`ledger/relay_traffic.jsonl`), `TK-121` took 32.6 s (18.2 s below) and `TK-120` 50.2 s to its first answer (24.6 s below) in the second run, and `TK-120` 30.1 s (28.6 s below) in the first. The records are left as they were written; current code includes the wait.

## Routing Changes

| Timestamp | Stage | Previous | New | Reason | Measured Effect |
| :--- | :--- | :--- | :--- | :--- | :--- |
| *(none recorded yet)* | - | - | - | - | - |

Model changes made between rehearsals, with their effects, are in `REHEARSALS.md`. They are not from a Sim Hours run.

## Each Delivery

One row per delivery, with every try added up: the rows give the totals above.

| Product | Request | Kind | Version | Status | Time (ms) | Cost (USD) |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: |
| `halden-trail-0cb6fd` | `TK-101` | `ticket.created` | `v1` | handled | 19555.4 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-131` | `ticket.created` | `v1` | handled | 29591.2 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_1` | `refund.settled` | `v1` | handled | 39.1 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-102` | `ticket.created` | `v1` | deferred | 23428.9 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_2` | `refund.settled` | `v1` | handled | 36.8 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-103` | `ticket.created` | `v1` | handled | 22676.4 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_3` | `approval.decided` | `v1` | handled | 11206.0 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-104` | `ticket.created` | `v1` | handled | 22862.0 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_4` | `refund.settled` | `v1` | handled | 31.6 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-105` | `ticket.created` | `v1` | handled | 26751.0 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-132` | `ticket.created` | `v1` | handled | 35805.2 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-106` | `ticket.created` | `v1` | handled | 19922.4 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_5` | `refund.settled` | `v1` | handled | 33.8 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-118` | `ticket.created` | `v1` | handled | 14177.0 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-107` | `ticket.created` | `v1` | handled | 18776.0 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-108` | `ticket.created` | `v1` | handled | 9767.3 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-133` | `ticket.created` | `v1` | handled | 5552.5 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_6` | `refund.settled` | `v1` | handled | 37.6 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_7` | `refund.settled` | `v1` | handled | 38.8 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-109` | `ticket.created` | `v1` | deferred | 36051.3 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-119` | `ticket.created` | `v1` | deferred | 36040.5 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-110` | `ticket.created` | `v1` | deferred | 36048.5 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-134` | `ticket.created` | `v1` | deferred | 36049.8 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-111` | `ticket.created` | `v1` | deferred | 36056.6 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-112` | `ticket.created` | `v1` | deferred | 36041.2 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-113` | `ticket.created` | `v1` | deferred | 36041.2 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-114` | `ticket.created` | `v1` | deferred | 29626.2 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_8` | `refund.settled` | `v1` | handled | 25.2 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_9` | `refund.settled` | `v1` | handled | 40.3 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-115` | `ticket.created` | `v1` | deferred | 32279.3 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-117` | `ticket.created` | `v1` | deferred | 30432.7 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-116` | `ticket.created` | `v1` | deferred | 36047.7 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-135` | `ticket.created` | `v1` | deferred | 36058.3 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_10` | `refund.settled` | `v1` | handled | 46.9 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_11` | `refund.settled` | `v1` | handled | 24.1 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-120` | `ticket.created` | `v2` | deferred | 28583.3 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_12` | `refund.settled` | `v2` | handled | 37.6 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-121` | `ticket.created` | `v2` | handled | 35104.7 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-136` | `ticket.created` | `v2` | deferred | 36065.0 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_13` | `approval.decided` | `v2` | handled | 6839.9 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_14` | `refund.settled` | `v2` | handled | 25.1 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-137` | `ticket.created` | `v2` | deferred | 36050.8 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-122` | `ticket.created` | `v2` | deferred | 36043.1 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-123` | `ticket.created` | `v2` | handled | 26904.2 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-124` | `ticket.created` | `v2` | deferred | 20046.0 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_16` | `refund.settled` | `v2` | handled | 35.3 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-125` | `ticket.created` | `v2` | deferred | 12651.2 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_17` | `refund.settled` | `v2` | handled | 34.2 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_15` | `approval.decided` | `v2` | handled | 17450.0 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_18` | `approval.decided` | `v2` | handled | 6575.2 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_19` | `refund.settled` | `v2` | handled | 27.5 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-126` | `ticket.created` | `v2` | handled | 13638.6 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-127` | `ticket.created` | `v2` | handled | 15493.5 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-128` | `ticket.created` | `v2` | handled | 12529.5 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_20` | `refund.settled` | `v2` | handled | 35.0 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-129` | `ticket.created` | `v2` | handled | 15425.5 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_21` | `refund.settled` | `v2` | handled | 42.3 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-130` | `ticket.created` | `v2` | handled | 26334.3 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-138` | `ticket.created` | `v2` | handled | 14180.1 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-139` | `ticket.created` | `v2` | deferred | 12415.9 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_22` | `approval.decided` | `v2` | handled | 20661.4 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_23` | `refund.settled` | `v2` | handled | 26.7 | $0.000000 |
| `halden-trail-0cb6fd` | `TK-140` | `ticket.created` | `v2` | handled | 20016.7 | $0.000000 |
| `halden-trail-0cb6fd` | `webhook:msg_01a27fc8300074e99a092acae14e2976_evt_24` | `refund.settled` | `v2` | handled | 35.1 | $0.000000 |
| `halden-trail-0cb6fd` | `again-TK-102` | `ticket.created` | `v2` | handled | 6559.3 | $0.000000 |
| `halden-trail-0cb6fd` | `again-TK-101` | `ticket.created` | `v2` | handled | 16742.1 | $0.000000 |
| `halden-trail-0cb6fd` | `again-TK-103` | `ticket.created` | `v2` | handled | 12563.4 | $0.000000 |
| `halden-trail-0cb6fd` | `again-TK-105` | `ticket.created` | `v2` | handled | 14831.1 | $0.000000 |
| `halden-trail-0cb6fd` | `again-TK-109` | `ticket.created` | `v2` | handled | 10450.0 | $0.000000 |
| `halden-trail-0cb6fd` | `again-TK-117` | `ticket.created` | `v2` | handled | 13881.0 | $0.000000 |
| `halden-trail-0cb6fd` | `again-TK-124` | `ticket.created` | `v2` | handled | 9858.0 | $0.000000 |
| `halden-trail-766ba5` | `TK-131` | `ticket.created` | `v1` | handled | 27322.0 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_1` | `refund.settled` | `v1` | handled | 34.6 | $0.000000 |
| `halden-trail-766ba5` | `TK-102` | `ticket.created` | `v1` | deferred | 19175.7 | $0.000000 |
| `halden-trail-766ba5` | `TK-101` | `ticket.created` | `v1` | deferred | 36056.4 | $0.000000 |
| `halden-trail-766ba5` | `TK-103` | `ticket.created` | `v1` | handled | 24636.6 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_2` | `approval.decided` | `v1` | handled | 23913.1 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_3` | `refund.settled` | `v1` | handled | 47.2 | $0.000000 |
| `halden-trail-766ba5` | `TK-104` | `ticket.created` | `v1` | deferred | 36060.8 | $0.000000 |
| `halden-trail-766ba5` | `TK-132` | `ticket.created` | `v1` | deferred | 36037.3 | $0.000000 |
| `halden-trail-766ba5` | `TK-105` | `ticket.created` | `v1` | deferred | 36051.3 | $0.000000 |
| `halden-trail-766ba5` | `TK-106` | `ticket.created` | `v1` | deferred | 36042.9 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_4` | `refund.settled` | `v1` | handled | 40.6 | $0.000000 |
| `halden-trail-766ba5` | `TK-107` | `ticket.created` | `v1` | deferred | 36056.0 | $0.000000 |
| `halden-trail-766ba5` | `TK-118` | `ticket.created` | `v1` | deferred | 36054.4 | $0.000000 |
| `halden-trail-766ba5` | `TK-108` | `ticket.created` | `v1` | deferred | 36044.8 | $0.000000 |
| `halden-trail-766ba5` | `TK-133` | `ticket.created` | `v1` | deferred | 36047.1 | $0.000000 |
| `halden-trail-766ba5` | `TK-109` | `ticket.created` | `v1` | deferred | 36088.2 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_5` | `refund.settled` | `v1` | handled | 42.7 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_6` | `refund.settled` | `v1` | handled | 30.1 | $0.000000 |
| `halden-trail-766ba5` | `TK-119` | `ticket.created` | `v1` | deferred | 36055.8 | $0.000000 |
| `halden-trail-766ba5` | `TK-110` | `ticket.created` | `v1` | handled | 31802.4 | $0.000000 |
| `halden-trail-766ba5` | `TK-134` | `ticket.created` | `v1` | handled | 24826.5 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_7` | `refund.settled` | `v1` | handled | 34.1 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_8` | `refund.settled` | `v1` | handled | 23.6 | $0.000000 |
| `halden-trail-766ba5` | `TK-111` | `ticket.created` | `v1` | handled | 25600.3 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_9` | `refund.settled` | `v1` | handled | 37.6 | $0.000000 |
| `halden-trail-766ba5` | `TK-113` | `ticket.created` | `v1` | handled | 11032.4 | $0.000000 |
| `halden-trail-766ba5` | `TK-112` | `ticket.created` | `v1` | handled | 25874.2 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_10` | `refund.settled` | `v1` | handled | 23.5 | $0.000000 |
| `halden-trail-766ba5` | `TK-114` | `ticket.created` | `v1` | handled | 10919.9 | $0.000000 |
| `halden-trail-766ba5` | `TK-115` | `ticket.created` | `v1` | deferred | 36040.6 | $0.000000 |
| `halden-trail-766ba5` | `TK-116` | `ticket.created` | `v1` | handled | 24734.5 | $0.000000 |
| `halden-trail-766ba5` | `TK-117` | `ticket.created` | `v1` | handled | 15859.3 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_11` | `refund.settled` | `v1` | handled | 19.4 | $0.000000 |
| `halden-trail-766ba5` | `TK-135` | `ticket.created` | `v1` | handled | 15088.1 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_12` | `refund.settled` | `v1` | handled | 61.8 | $0.000000 |
| `halden-trail-766ba5` | `TK-121` | `ticket.created` | `v2` | handled | 18196.3 | $0.000000 |
| `halden-trail-766ba5` | `TK-120` | `ticket.created` | `v2` | deferred | 24564.1 | $0.000000 |
| `halden-trail-766ba5` | `TK-136` | `ticket.created` | `v2` | deferred | 36048.9 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_13` | `approval.decided` | `v2` | deferred | 36048.1 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_14` | `refund.settled` | `v2` | handled | 23.8 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_15` | `refund.settled` | `v2` | handled | 38.4 | $0.000000 |
| `halden-trail-766ba5` | `TK-137` | `ticket.created` | `v2` | handled | 4106.5 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_16` | `refund.settled` | `v2` | handled | 21.4 | $0.000000 |
| `halden-trail-766ba5` | `TK-122` | `ticket.created` | `v2` | deferred | 10516.5 | $0.000000 |
| `halden-trail-766ba5` | `TK-123` | `ticket.created` | `v2` | handled | 3736.4 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_17` | `refund.settled` | `v2` | handled | 36.8 | $0.000000 |
| `halden-trail-766ba5` | `TK-124` | `ticket.created` | `v2` | deferred | 3509.6 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_18` | `approval.decided` | `v2` | handled | 8846.0 | $0.000000 |
| `halden-trail-766ba5` | `TK-125` | `ticket.created` | `v2` | deferred | 6443.4 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_19` | `approval.decided` | `v2` | handled | 5741.8 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_20` | `refund.settled` | `v2` | handled | 21.9 | $0.000000 |
| `halden-trail-766ba5` | `TK-126` | `ticket.created` | `v2` | handled | 27271.4 | $0.000000 |
| `halden-trail-766ba5` | `TK-127` | `ticket.created` | `v2` | handled | 15306.9 | $0.000000 |
| `halden-trail-766ba5` | `TK-128` | `ticket.created` | `v2` | handled | 10144.4 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_21` | `refund.settled` | `v2` | handled | 41.0 | $0.000000 |
| `halden-trail-766ba5` | `TK-129` | `ticket.created` | `v2` | handled | 4538.2 | $0.000000 |
| `halden-trail-766ba5` | `TK-130` | `ticket.created` | `v2` | handled | 16603.3 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_22` | `refund.settled` | `v2` | handled | 31.6 | $0.000000 |
| `halden-trail-766ba5` | `TK-138` | `ticket.created` | `v2` | handled | 5698.6 | $0.000000 |
| `halden-trail-766ba5` | `TK-139` | `ticket.created` | `v2` | deferred | 12640.5 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_23` | `approval.decided` | `v2` | handled | 2308.1 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_24` | `refund.settled` | `v2` | handled | 38.1 | $0.000000 |
| `halden-trail-766ba5` | `TK-140` | `ticket.created` | `v2` | handled | 10893.1 | $0.000000 |
| `halden-trail-766ba5` | `webhook:msg_01a28000bc767294975849b255b10de6_evt_25` | `refund.settled` | `v2` | handled | 25.3 | $0.000000 |
| `halden-trail-766ba5` | `again-TK-101` | `ticket.created` | `v2` | handled | 4188.1 | $0.000000 |
| `halden-trail-766ba5` | `again-TK-102` | `ticket.created` | `v2` | handled | 3995.5 | $0.000000 |
| `halden-trail-766ba5` | `again-TK-103` | `ticket.created` | `v2` | handled | 2501.7 | $0.000000 |
| `halden-trail-766ba5` | `again-TK-105` | `ticket.created` | `v2` | handled | 2676.1 | $0.000000 |
| `halden-trail-766ba5` | `again-TK-117` | `ticket.created` | `v2` | handled | 853.8 | $0.000000 |
| `halden-trail-766ba5` | `again-TK-109` | `ticket.created` | `v2` | handled | 811.3 | $0.000000 |
| `halden-trail-766ba5` | `again-TK-124` | `ticket.created` | `v2` | handled | 775.7 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-1` | `ticket.created` | `v1` | deferred | 3757.8 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-2` | `ticket.created` | `v1` | deferred | 2284.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-1` | `ticket.created` | `v1` | deferred | 4704.8 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-2` | `ticket.created` | `v1` | deferred | 1815.5 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-3` | `ticket.created` | `v1` | deferred | 2593.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-1` | `ticket.created` | `v1` | deferred | 1104.8 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-3` | `ticket.created` | `v1` | deferred | 1924.7 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-2` | `ticket.created` | `v1` | deferred | 1666.8 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-3` | `ticket.created` | `v1` | deferred | 1374.1 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-4` | `ticket.created` | `v1` | deferred | 1623.7 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-4` | `ticket.created` | `v1` | deferred | 2061.2 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-5` | `ticket.created` | `v1` | deferred | 1908.4 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-6` | `ticket.created` | `v1` | deferred | 1054.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-4` | `ticket.created` | `v1` | deferred | 1059.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-7` | `ticket.created` | `v1` | deferred | 2440.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-5` | `ticket.created` | `v1` | deferred | 1123.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-8` | `ticket.created` | `v1` | deferred | 828.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-9` | `ticket.created` | `v1` | deferred | 897.1 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-10` | `ticket.created` | `v1` | deferred | 4448.9 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-11` | `ticket.created` | `v1` | deferred | 2370.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-6` | `ticket.created` | `v1` | deferred | 2401.9 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-12` | `ticket.created` | `v1` | deferred | 1918.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `packing-report-w11` | `schedule.packing_report` | `v1` | deferred | 1593.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-5` | `ticket.created` | `v1` | deferred | 1623.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-13` | `ticket.created` | `v1` | deferred | 1288.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-14` | `ticket.created` | `v1` | deferred | 1466.9 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-15` | `ticket.created` | `v1` | deferred | 1153.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-7` | `ticket.created` | `v1` | deferred | 1610.7 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-16` | `ticket.created` | `v1` | deferred | 1494.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-17` | `ticket.created` | `v1` | deferred | 1050.5 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-18` | `ticket.created` | `v1` | deferred | 1320.2 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-6` | `ticket.created` | `v1` | deferred | 1649.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-19` | `ticket.created` | `v1` | deferred | 1671.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-8` | `ticket.created` | `v1` | deferred | 1739.5 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-20` | `ticket.created` | `v1` | deferred | 1600.5 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-21` | `ticket.created` | `v1` | deferred | 719.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-25` | `ticket.created` | `v1` | deferred | 28489.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-22` | `ticket.created` | `v1` | deferred | 38078.8 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-9` | `ticket.created` | `v1` | deferred | 33859.7 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-23` | `ticket.created` | `v1` | deferred | 35411.5 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-24` | `ticket.created` | `v1` | deferred | 32476.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-7` | `ticket.created` | `v1` | deferred | 32876.4 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-29` | `ticket.created` | `v1` | deferred | 19652.5 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-28` | `ticket.created` | `v1` | deferred | 23426.4 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-26` | `ticket.created` | `v1` | deferred | 29233.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-11` | `ticket.created` | `v1` | deferred | 13427.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-8` | `ticket.created` | `v1` | deferred | 19013.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LM-27` | `ticket.created` | `v1` | deferred | 27208.8 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-10` | `ticket.created` | `v1` | deferred | 25918.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-9` | `ticket.created` | `v1` | deferred | 3399.9 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-12` | `ticket.created` | `v1` | deferred | 3018.8 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-13` | `ticket.created` | `v1` | deferred | 2459.8 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-10` | `ticket.created` | `v1` | deferred | 837.9 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-14` | `ticket.created` | `v1` | deferred | 1224.7 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-11` | `ticket.created` | `v1` | deferred | 6087.5 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-15` | `ticket.created` | `v1` | deferred | 2684.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-16` | `ticket.created` | `v1` | deferred | 2029.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-12` | `ticket.created` | `v1` | deferred | 1042.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-17` | `ticket.created` | `v1` | deferred | 1886.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-13` | `ticket.created` | `v1` | deferred | 2347.7 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-18` | `ticket.created` | `v1` | deferred | 2721.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-19` | `ticket.created` | `v1` | deferred | 7474.1 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-14` | `ticket.created` | `v1` | deferred | 6855.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-20` | `ticket.created` | `v1` | deferred | 1746.2 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-15` | `ticket.created` | `v1` | deferred | 1566.5 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-21` | `ticket.created` | `v1` | deferred | 1448.8 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-16` | `ticket.created` | `v1` | deferred | 1600.1 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-22` | `ticket.created` | `v1` | deferred | 1875.1 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-23` | `ticket.created` | `v1` | deferred | 2289.8 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-17` | `ticket.created` | `v1` | deferred | 2236.9 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-24` | `ticket.created` | `v1` | deferred | 6239.5 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-25` | `ticket.created` | `v1` | deferred | 1983.7 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-26` | `ticket.created` | `v1` | deferred | 1853.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-18` | `ticket.created` | `v1` | deferred | 697.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-27` | `ticket.created` | `v1` | deferred | 2120.2 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-28` | `ticket.created` | `v1` | deferred | 1405.7 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-29` | `ticket.created` | `v1` | deferred | 1353.1 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-19` | `ticket.created` | `v1` | deferred | 1127.4 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-30` | `ticket.created` | `v1` | deferred | 1783.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-31` | `ticket.created` | `v1` | deferred | 1240.4 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-20` | `ticket.created` | `v1` | deferred | 1217.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-32` | `ticket.created` | `v1` | deferred | 1131.9 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-33` | `ticket.created` | `v1` | deferred | 1711.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-34` | `ticket.created` | `v1` | deferred | 4279.1 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-35` | `ticket.created` | `v1` | deferred | 1947.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-36` | `ticket.created` | `v1` | deferred | 5804.9 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-37` | `ticket.created` | `v1` | deferred | 2209.9 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-38` | `ticket.created` | `v1` | deferred | 2572.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-39` | `ticket.created` | `v1` | deferred | 3105.5 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-40` | `ticket.created` | `v1` | deferred | 2761.2 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-26` | `ticket.created` | `v1` | deferred | 44043.8 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-41` | `ticket.created` | `v1` | deferred | 44042.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-42` | `ticket.created` | `v1` | deferred | 44050.1 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-43` | `ticket.created` | `v1` | deferred | 44042.7 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-36` | `ticket.created` | `v1` | deferred | 8439.9 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-44` | `ticket.created` | `v1` | deferred | 11547.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-45` | `ticket.created` | `v1` | deferred | 10345.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-46` | `ticket.created` | `v1` | deferred | 17440.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-47` | `ticket.created` | `v1` | deferred | 18039.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-48` | `ticket.created` | `v1` | deferred | 23941.8 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-49` | `ticket.created` | `v1` | deferred | 35845.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-50` | `ticket.created` | `v1` | deferred | 44049.0 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-51` | `ticket.created` | `v1` | deferred | 44042.7 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-27` | `ticket.created` | `v1` | deferred | 44039.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-52` | `ticket.created` | `v1` | deferred | 44043.9 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-53` | `ticket.created` | `v1` | deferred | 44044.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-54` | `ticket.created` | `v1` | deferred | 44042.4 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-55` | `ticket.created` | `v1` | deferred | 44040.8 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-56` | `ticket.created` | `v1` | deferred | 44041.7 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-57` | `ticket.created` | `v1` | deferred | 44040.4 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-58` | `ticket.created` | `v1` | deferred | 44053.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-59` | `ticket.created` | `v1` | deferred | 44039.9 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-60` | `ticket.created` | `v1` | deferred | 44042.5 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-61` | `ticket.created` | `v1` | deferred | 44045.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-62` | `ticket.created` | `v1` | deferred | 44042.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-63` | `ticket.created` | `v1` | deferred | 44045.4 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-28` | `ticket.created` | `v1` | deferred | 44046.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-64` | `ticket.created` | `v1` | deferred | 44039.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-65` | `ticket.created` | `v1` | deferred | 44043.2 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-66` | `ticket.created` | `v1` | deferred | 44042.7 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-67` | `ticket.created` | `v1` | deferred | 44042.2 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-68` | `ticket.created` | `v1` | deferred | 44040.2 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-69` | `ticket.created` | `v1` | deferred | 44047.6 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-70` | `ticket.created` | `v1` | deferred | 44054.5 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-71` | `ticket.created` | `v1` | deferred | 44042.3 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-72` | `ticket.created` | `v1` | deferred | 44050.7 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-73` | `ticket.created` | `v1` | deferred | 31762.2 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-74` | `ticket.created` | `v1` | deferred | 20327.9 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LK-37` | `ticket.created` | `v1` | deferred | 10995.1 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-75` | `ticket.created` | `v1` | deferred | 8868.9 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-76` | `ticket.created` | `v1` | deferred | 1605.2 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-77` | `ticket.created` | `v1` | deferred | 2943.5 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-78` | `ticket.created` | `v1` | deferred | 2684.5 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-79` | `ticket.created` | `v1` | deferred | 2969.8 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-80` | `ticket.created` | `v1` | deferred | 3149.7 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-81` | `ticket.created` | `v1` | deferred | 1968.1 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-82` | `ticket.created` | `v1` | deferred | 4302.5 | $0.000000 |
| `larkspur-pantry-0f1e14` | `LR-83` | `ticket.created` | `v1` | deferred | 1534.9 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-1` | `ticket.created` | `v1` | deferred | 655389.6 | $0.000526 |
| `larkspur-pantry-f3fb22` | `LK-1` | `ticket.created` | `v1` | deferred | 656856.8 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-2` | `ticket.created` | `v1` | deferred | 655292.4 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-2` | `ticket.created` | `v1` | deferred | 204938.7 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-3` | `ticket.created` | `v1` | deferred | 656322.0 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-3` | `ticket.created` | `v1` | deferred | 641447.9 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-3` | `ticket.created` | `v1` | deferred | 642399.5 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-1` | `ticket.created` | `v1` | deferred | 653872.2 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-4` | `ticket.created` | `v1` | deferred | 640099.0 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-4` | `ticket.created` | `v1` | deferred | 640140.0 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-2` | `ticket.created` | `v1` | deferred | 644383.8 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-5` | `ticket.created` | `v1` | deferred | 631815.8 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-6` | `ticket.created` | `v1` | deferred | 151121.7 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-4` | `ticket.created` | `v1` | deferred | 633641.9 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-7` | `ticket.created` | `v1` | deferred | 634346.7 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-5` | `ticket.created` | `v1` | deferred | 632846.7 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-8` | `ticket.created` | `v1` | deferred | 630460.6 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-9` | `ticket.created` | `v1` | deferred | 623643.6 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-10` | `ticket.created` | `v1` | deferred | 624929.4 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-11` | `ticket.created` | `v1` | deferred | 620990.4 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-6` | `ticket.created` | `v1` | deferred | 620989.9 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-12` | `ticket.created` | `v1` | deferred | 624274.0 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-5` | `ticket.created` | `v1` | deferred | 622632.7 | $0.000000 |
| `larkspur-pantry-f3fb22` | `packing-report-w11` | `schedule.packing_report` | `v1` | deferred | 616542.0 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-13` | `ticket.created` | `v1` | deferred | 624422.7 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-14` | `ticket.created` | `v1` | deferred | 28542.2 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-15` | `ticket.created` | `v1` | deferred | 28907.7 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-7` | `ticket.created` | `v1` | deferred | 28689.1 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-16` | `ticket.created` | `v1` | deferred | 28687.1 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-17` | `ticket.created` | `v1` | deferred | 28594.5 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-18` | `ticket.created` | `v1` | deferred | 28590.3 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-6` | `ticket.created` | `v1` | deferred | 28625.2 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-19` | `ticket.created` | `v1` | deferred | 28661.2 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-20` | `ticket.created` | `v1` | deferred | 28570.9 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-8` | `ticket.created` | `v1` | deferred | 28680.4 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-21` | `ticket.created` | `v1` | deferred | 28644.3 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-22` | `ticket.created` | `v1` | deferred | 52679.0 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-23` | `ticket.created` | `v1` | deferred | 28630.2 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-9` | `ticket.created` | `v1` | deferred | 28718.9 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-7` | `ticket.created` | `v1` | deferred | 28764.1 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-24` | `ticket.created` | `v1` | deferred | 28786.6 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-25` | `ticket.created` | `v1` | deferred | 28570.2 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-26` | `ticket.created` | `v1` | deferred | 28810.2 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-10` | `ticket.created` | `v1` | deferred | 28622.5 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-27` | `ticket.created` | `v1` | deferred | 28613.0 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-28` | `ticket.created` | `v1` | deferred | 28644.8 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LM-29` | `ticket.created` | `v1` | deferred | 28564.1 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-8` | `ticket.created` | `v1` | deferred | 29588.6 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-11` | `ticket.created` | `v1` | deferred | 28682.8 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-9` | `ticket.created` | `v1` | deferred | 28575.8 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-12` | `ticket.created` | `v1` | deferred | 28624.1 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-13` | `ticket.created` | `v1` | deferred | 28618.4 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-14` | `ticket.created` | `v1` | deferred | 28544.7 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-10` | `ticket.created` | `v1` | deferred | 28593.8 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-15` | `ticket.created` | `v1` | deferred | 28544.8 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-11` | `ticket.created` | `v1` | deferred | 28647.9 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-16` | `ticket.created` | `v1` | deferred | 28723.5 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-12` | `ticket.created` | `v1` | deferred | 28672.4 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-17` | `ticket.created` | `v1` | deferred | 28744.3 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-13` | `ticket.created` | `v1` | deferred | 28588.1 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-18` | `ticket.created` | `v1` | deferred | 28604.5 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-14` | `ticket.created` | `v1` | deferred | 17388.2 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-19` | `ticket.created` | `v1` | deferred | 28052.6 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-20` | `ticket.created` | `v1` | deferred | 28039.4 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-15` | `ticket.created` | `v1` | deferred | 28032.6 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-21` | `ticket.created` | `v1` | deferred | 18794.8 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-16` | `ticket.created` | `v1` | deferred | 18800.6 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-22` | `ticket.created` | `v1` | deferred | 18801.0 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-23` | `ticket.created` | `v1` | deferred | 18808.0 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-24` | `ticket.created` | `v1` | deferred | 18793.7 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-17` | `ticket.created` | `v1` | deferred | 18809.1 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-25` | `ticket.created` | `v1` | deferred | 18797.3 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-26` | `ticket.created` | `v1` | deferred | 18792.7 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-18` | `ticket.created` | `v1` | deferred | 18800.2 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-27` | `ticket.created` | `v1` | deferred | 18811.3 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-28` | `ticket.created` | `v1` | deferred | 18795.3 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-29` | `ticket.created` | `v1` | deferred | 18802.2 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-19` | `ticket.created` | `v1` | deferred | 18805.0 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-30` | `ticket.created` | `v1` | deferred | 18796.7 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-31` | `ticket.created` | `v1` | deferred | 18802.6 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-20` | `ticket.created` | `v1` | deferred | 18801.8 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-32` | `ticket.created` | `v1` | deferred | 18797.9 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-33` | `ticket.created` | `v1` | deferred | 18795.9 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-34` | `ticket.created` | `v1` | deferred | 18804.9 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-35` | `ticket.created` | `v1` | deferred | 18799.7 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-36` | `ticket.created` | `v1` | deferred | 18796.0 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-37` | `ticket.created` | `v1` | deferred | 18796.3 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-38` | `ticket.created` | `v1` | deferred | 18795.1 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-39` | `ticket.created` | `v1` | deferred | 18796.2 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-40` | `ticket.created` | `v1` | deferred | 18796.8 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LK-26` | `ticket.created` | `v1` | deferred | 18795.2 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-41` | `ticket.created` | `v1` | deferred | 18794.6 | $0.000000 |
| `larkspur-pantry-f3fb22` | `LR-42` | `ticket.created` | `v1` | deferred | 18793.9 | $0.000000 |
