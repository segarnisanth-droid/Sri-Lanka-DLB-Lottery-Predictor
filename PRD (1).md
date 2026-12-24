# PRD: DLB Lottery Number Predictor

> **Please note:** This tool suggests numbers based on trends in past draws. It does not guarantee wins. Lottery draws are random, so past trends have not been shown to improve the odds. Independent project, not affiliated with the Development Lotteries Board (DLB) of Sri Lanka.

## 1. Overview

A Python-based number predictor for DLB lotteries. It studies recent draws using several data sampling and trend methods, combines them into one view, and suggests 10 sets of numbers per game for the next draw.

The predictor adapts. After each new draw it checks which methods scored best and gives them more influence over the next prediction.

## 2. Problem

People who play the lottery often choose numbers by habit, birthdays or guesswork. Those who want to use past draws have to study them by hand, and usually rely on one simple method, such as counting the most frequent numbers.

## 3. Product goal

Give users a quick, data-driven way to choose their numbers, using many trend methods instead of one, and show openly how those predictions perform.

### Goals

- Find number trends in recent draws using multiple sampling methods.
- Combine those methods into a single prediction.
- Learn from every new draw and adjust automatically.
- Compare performance with random picks, so users can judge the results themselves.

### Non-goals

- Guaranteeing wins or claiming better odds.
- Serving as a results website or results archive. Past draws are only an input to the predictor.
- Selling tickets or checking prizes.

## 4. Target users

- Lottery players who want a data-driven way to choose numbers.
- Data and Python enthusiasts interested in trend modelling.

## 5. How the predictor finds a trend

This is the core of the product. No single method decides the numbers. Each one looks at the data differently, and the learner combines them.

### 5.1 Sampling the data

| Method | What it does |
|---|---|
| **Rolling 45-day window** | Uses only recent draws, so the trend stays current. |
| **Recency weighting** | Samples the window four ways: all draws equal, or older draws losing half their weight every 7, 15 or 30 days. |
| **Position-by-position analysis** | For digit games, studies each digit position separately. |

### 5.2 Detecting the trend

| Method | What it does |
|---|---|
| **Hot number scoring** | Favours numbers that appear more often, at three strengths: mild, medium and strong. |
| **Bayesian smoothing** | Stops a few lucky appearances from looking like a strong trend, at three levels of caution. |
| **Sum trend forecast** | Estimates the total of the next draw's numbers from the recent pattern of totals (AR(1) model plus a moving average). |

### 5.3 Combining the methods

The 4 recency weightings, 3 hot number strengths and 3 smoothing levels make **36 trend models**. A random baseline is added as a 37th for comparison.

- Every model predicts each draw using only the draws before it.
- Each is scored on how much probability it gave to the numbers that came out.
- Better-scoring models gain influence, and older scores gradually fade (Bayesian model averaging with a forgetting factor).

### 5.4 Producing the prediction

- Numbers are sampled at random, with trending numbers more likely to be chosen.
- For each suggestion, 12 candidate sets are drawn, and the one closest to the forecast total is kept.
- Bonus letters, zodiac signs and super numbers are also sampled using recent trends.
- The result is 10 different suggestions per game.

```
Recent draws -> 36 trend models + random baseline -> weighted mix -> 10 suggestions
                        ^                                                  |
                        +------------ learn from the next draw <-----------+
```

## 6. User experience

1. The user runs the predictor once a day.
2. It learns from any new draws.
3. It prints 10 suggestions per game for the next draw.
4. It shows the leading trend model, its weight, and performance against random picks.

```bash
pip install numpy pandas requests scipy

python3 dlb_lottery.py            # adaptive predictor (recommended)
python3 dlb_lottery.py --fixed    # one fixed trend model, no learning
```

Keep the `dlb_data/` folder between runs, because it holds what the predictor has learned.

**Games covered:** Shanida Wasana, Lagna Wasana, Sasiri, Ada Kotipathi, Supiri Dhana Sampatha, Super Ball, Jaya Sampatha and Kapruka.

## 7. Key requirements

| Requirement | Why it matters |
|---|---|
| Use multiple trend models, not one | Avoids depending on a single view of the data |
| Score each draw before learning from it | Keeps the performance figures fair |
| Adjust model weights after every new draw | Keeps predictions current |
| Save and grade every adaptive suggestion | Gives users a real track record |
| Show results against random picks | Lets users judge the predictor honestly |

## 8. Success measures

- 10 suggestions are produced for every game on each daily run.
- Every saved suggestion is graded once its draw result is available.
- **Average matches** are reported against the number expected from random picks.
- **Skill score** is reported on every run: 0 equals random, and above 0 is better than random. Because draws are random, a long-run score around or slightly below 0 is expected.

## 9. Risks and limitations

- **Randomness:** a trend in past draws may be chance and may not continue.
- **Short-term luck:** a good run over a few draws does not prove the predictor works.
- **Data source:** predictions depend on dlb.lk being available and keeping its current layout.
- **Rule changes:** number ranges are set in the code and may need updating.

## 10. Possible future work

- Test more window lengths, such as 30, 90 and 180 days
- Add number pair and gap analysis
- Charts showing trends and performance over time
- A simple web or mobile interface

## 11. Responsible play

Suggestions are for information and entertainment. Play only if you are of legal age, and never spend more than you can afford to lose.
