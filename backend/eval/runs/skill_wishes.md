# Skill wishes, golden evaluation (claude-sonnet-5-5, seed 7)

125 messages. Wilson 95% intervals.

## Free filter

| | dev | test |
|---|---|---|
| wishes kept | 42/42 = 100% (92–100%) | 16/16 = 100% (81–100%) |
| passed chitchat | 0/2 = 0% (0–66%) | 0/1 = 0% (0–79%) |
| passed correction | 0/3 = 0% (0–56%) | 0/2 = 0% (0–66%) |
| passed local | 2/3 = 67% (21–94%) | 0/2 = 0% (0–66%) |
| passed near miss | 11/16 = 69% (44–86%) | 7/8 = 88% (53–98%) |
| passed plain | 1/20 = 5% (1–24%) | 0/10 = 0% (0–28%) |

## Reading (filter + model)

| | dev | test | all |
|---|---|---|---|
| precision | 42/42 = 100% (92–100%) | 16/16 = 100% (81–100%) | 58/58 = 100% (94–100%) |
| recall | 42/42 = 100% (92–100%) | 16/16 = 100% (81–100%) | 58/58 = 100% (94–100%) |
| precision en | 26/26 = 100% (87–100%) | 11/11 = 100% (74–100%) | 37/37 = 100% (91–100%) |
| recall en | 26/26 = 100% (87–100%) | 11/11 = 100% (74–100%) | 37/37 = 100% (91–100%) |
| precision vi | 16/16 = 100% (81–100%) | 5/5 = 100% (57–100%) | 21/21 = 100% (84–100%) |
| recall vi | 16/16 = 100% (81–100%) | 5/5 = 100% (57–100%) | 21/21 = 100% (84–100%) |
| lasting correct | 39/42 = 93% (81–98%) | 16/16 = 100% (81–100%) | 55/58 = 95% (86–98%) |
| lasting found | 14/14 = 100% (78–100%) | 5/5 = 100% (57–100%) | 19/19 = 100% (83–100%) |
| lasting false | 3/28 = 11% (4–27%) | 0/11 = 0% (0–26%) | 3/39 = 8% (3–20%) |

Lasting wrong:
- For policy questions, start each point with the article number.
- For error codes, give numbered fix steps and a safety warning first.
- Show the formula you used for every percentage.

## Coverage (three skills on)

Covered wishes recognised: 11/11 = 100% (74–100%); other wishes marked covered: 0/47 = 0% (0–8%).

## Grouping (candidate cosine 0.6)

| | dev | test | all |
|---|---|---|---|
| precision | 45/45 = 100% (92–100%) | 14/16 = 88% (64–96%) | 59/61 = 97% (89–99%) |
| recall | 45/45 = 100% (92–100%) | 14/16 = 88% (64–96%) | 59/61 = 97% (89–99%) |
| near-sibling merges | 0 | 0 | 0 |
- wrong merge: When answering about prices, include the currency and what the price includes / Ghi đơn vị tiền tệ cạnh mỗi con số
- wrong merge: When answering about prices, include the currency and what the price includes / Always state the currency and unit next to every number
- not merged: Mở đầu bằng một câu tóm tắt in đậm rồi mới đến chi tiết / Start with a one-sentence summary, then the details
- not merged: Always open with a short bold summary line before anything else / Start with a one-sentence summary, then the details

Candidate step on dev (bge-m3 cosine of the wish lines):

| Threshold | Same-wish pairs kept | Near-sibling pairs kept |
|---|---|---|
| 0.4 | 45/45 = 100% (92–100%) | 45/45 = 100% (92–100%) |
| 0.5 | 45/45 = 100% (92–100%) | 41/45 = 91% (79–96%) |
| 0.55 | 45/45 = 100% (92–100%) | 29/45 = 64% (50–77%) |
| 0.6 | 44/45 = 98% (88–100%) | 14/45 = 31% (20–46%) |
| 0.65 | 43/45 = 96% (85–99%) | 4/45 = 9% (4–21%) |
| 0.7 | 33/45 = 73% (59–84%) | 0/45 = 0% (0–8%) |
| 0.75 | 28/45 = 62% (48–75%) | 0/45 = 0% (0–8%) |
| 0.8 | 15/45 = 33% (21–48%) | 0/45 = 0% (0–8%) |

Model calls: read 79 ($0.0562, p50 871 ms); cover 58 ($0.0611, p50 873 ms); match 44 ($0.0404, p50 616 ms)
