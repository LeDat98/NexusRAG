# Top-10 frequent questions on a simulated history (claude-sonnet-5-5)

Each history: 10 frequent questions asked 6, 5, 5, 4, 4, 3, 3, 3, 2, 2 times in different wordings, plus 25 one-off questions (siblings of the frequent ones first). Real Postgres, bge-m3 and model.

*cold*: the whole history is there before the first read (a first visit after deploying); *incremental*: a read after every five questions. Each read is one GET /prompts with the production time budget for model calls; what is left waits for the next read.

| Seed | Reads | Questions | True top 10 found | Exact count | Split | Wrong groups in top 10 | Mixed groups | Read latency (ms) | Reads until settled | Steady read p50 (ms) | Model calls | Cost |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | cold | 62 | 9/10 | 8/10 | 1 | 0 | 0 | p50 3313, max 7004 | 5 | 7.8 | 22 | $0.016 |
| 1 | incremental | 62 | 9/10 | 8/10 | 1 | 0 | 0 | p50 1270, max 3908 | 1 | 6.2 | 23 | $0.0157 |
| 2 | cold | 62 | 9/10 | 9/10 | 0 | 0 | 0 | p50 3070, max 7792 | 6 | 23.8 | 23 | $0.0259 |
| 2 | incremental | 62 | 9/10 | 9/10 | 0 | 0 | 0 | p50 1695, max 3956 | 1 | 6.2 | 25 | $0.0241 |
| 3 | cold | 62 | 10/10 | 10/10 | 0 | 0 | 0 | p50 3271, max 8113 | 7 | 5.6 | 22 | $0.0244 |
| 3 | incremental | 62 | 10/10 | 10/10 | 0 | 0 | 0 | p50 1960, max 3714 | 1 | 6.3 | 23 | $0.0221 |

Overall: 56/60 frequent questions found, 54/60 with the exact count; 0 mixed groups.

Seed 1 cold: top 10 = What month did Helios open the Gdansk plant? (6); Mục tiêu doanh thu 2025 của Sao Mai? (5); Làm thêm vào cuối tuần được trả bao nhiêu? (4); Nghỉ cưới được bao nhiêu ngày? (4); How many robots a year can the Gdansk plant build? (3); Nhân viên được hỗ trợ tiền nhà bao nhiêu? (3); What caused the drop in Borealis Drones' revenue in 2024? (3); What was Helios gross margin in 2024? (3); Công ty hỗ trợ nhà ở thế nào? (2); Atlas-7 battery runtime per charge? (2)
  split: ['hr-nha-o']
  missing: ['x-saomai-export']

Seed 1 incremental: top 10 = What month did Helios open the Gdansk plant? (6); Mục tiêu doanh thu 2025 của Sao Mai? (5); Làm thêm vào cuối tuần được trả bao nhiêu? (4); Nghỉ cưới được bao nhiêu ngày? (4); How many robots a year can the Gdansk plant build? (3); Nhân viên được hỗ trợ tiền nhà bao nhiêu? (3); What caused the drop in Borealis Drones' revenue in 2024? (3); What was Helios gross margin in 2024? (3); Công ty hỗ trợ nhà ở thế nào? (2); Atlas-7 battery runtime per charge? (2)
  split: ['hr-nha-o']
  missing: ['x-saomai-export']

Seed 2 cold: top 10 = Why did Borealis revenue fall in 2024? (6); How much revenue did Borealis make in 2024? (5); Compare operating margins of Helios and Borealis (5); Tiền ăn ca mỗi suất là bao nhiêu? (4); How do I clear error E-4012? (4); Làm thêm vào cuối tuần được trả bao nhiêu? (3); Nghỉ ốm được hưởng lương thế nào? (3); Will Helios pay a dividend for 2024? (3); Vốn đầu tư nhà máy Đà Nẵng là bao nhiêu? (2)
  missing: ['hr-nha-o']

Seed 2 incremental: top 10 = Why did Borealis revenue fall in 2024? (6); How much revenue did Borealis make in 2024? (5); Compare operating margins of Helios and Borealis (5); Tiền ăn ca mỗi suất là bao nhiêu? (4); How do I clear error E-4012? (4); Làm thêm vào cuối tuần được trả bao nhiêu? (3); Nghỉ ốm được hưởng lương thế nào? (3); Will Helios pay a dividend for 2024? (3); Vốn đầu tư nhà máy Đà Nẵng là bao nhiêu? (2)
  missing: ['hr-nha-o']
