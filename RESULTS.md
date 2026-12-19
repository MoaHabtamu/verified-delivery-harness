# Results

Computed directly from `ledger/stages.jsonl`, `ledger/releases.jsonl`, `ledger/routing_changes.jsonl`, and `deliveries/*.jsonl`.

## Totals

- **Stage runs recorded:** 24
- **Accepted releases:** 4
- **Total build tokens:** 0 input / 0 output
- **Total build/stage cost (USD):** $0.000000
- **Total build/stage time (s):** 867.56s
- **Total deliveries served:** 143. Each is counted once however often it was tried; 13 repeats answered from memory are left out, and 49 are events (an approval decided, a refund settled).
- **Total delivery model cost (USD):** $0.000000
- **Avg cost per delivery (USD):** $0.000000

## Cost and Time per Stage

| Stage | Runs | Input Tokens | Output Tokens | Total Cost (USD) | Avg Cost (USD) | Total Time (s) | Avg Time (s) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `analyse` | 4 | 0 | 0 | $0.000000 | $0.000000 | 0.10 | 0.02 |
| `deploy` | 4 | 0 | 0 | $0.000000 | $0.000000 | 48.30 | 12.07 |
| `discover` | 4 | 0 | 0 | $0.000000 | $0.000000 | 736.35 | 184.09 |
| `evaluate` | 4 | 0 | 0 | $0.000000 | $0.000000 | 78.02 | 19.51 |
| `examine` | 4 | 0 | 0 | $0.000000 | $0.000000 | 0.28 | 0.07 |
| `implement` | 4 | 0 | 0 | $0.000000 | $0.000000 | 4.51 | 1.13 |

## Cost and Time per Accepted Release / Change

| Product | Version | Order ID | Commit SHA | Stages | Cost (USD) | Time (s) |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: |
| `halden-trail-0cb6fd` | `v1` | `halden-order-1` | `bebe22c1eb9d` | 6 | $0.000000 | 263.81 |
| `halden-trail-0cb6fd` | `v2` | `halden-change-1` | `9e5a6346eef7` | 6 | $0.000000 | 159.10 |
| `halden-trail-766ba5` | `v1` | `halden-order-1` | `a0785412ae83` | 6 | $0.000000 | 370.49 |
| `halden-trail-766ba5` | `v2` | `halden-change-1` | `ede3b544a608` | 6 | $0.000000 | 74.16 |

## Deliveries Summary (with Cost per Delivery)

| Run ID | Product | Deliveries | Handled | Deferred | Rejected | Errors | Avg Latency (ms) | Replays Cached | Total Cost (USD) | Cost / Delivery (USD) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `01a27fc8-3000-74e9-9a09-2acae14e2976` | `halden-trail-0cb6fd` | 71 | 51 | 20 | 0 | 0 | 16554.8 | 7 | $0.000000 | $0.000000 |
| `01a28000-bc76-7294-9758-49b255b10de6` | `halden-trail-766ba5` | 72 | 52 | 20 | 0 | 0 | 13792.5 | 6 | $0.000000 | $0.000000 |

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
