# Sri Lanka DLB Lottery Predictor

An open-source **DLB lottery number predictor** for Sri Lanka, written in Python. It studies recent draws with 36 trend models, learns from every new result, and suggests 10 sets of numbers per game for the next draw.

> **Please note:** This tool does not guarantee wins. Lottery draws are random, and past trends have not been shown to improve the odds. This is an unofficial project, not affiliated with the Development Lotteries Board (DLB).

## Supported DLB lotteries

- Shanida Wasana
- Lagna Wasana
- Sasiri
- Ada Kotipathi
- Supiri Dhana Sampatha
- Super Ball
- Jaya Sampatha
- Kapruka

## How the lottery predictor works

1. **Samples recent draws.** Uses a rolling 45-day window, with several ways of giving newer draws more weight.
2. **Finds number trends.** Combines hot number scoring, Bayesian smoothing and a forecast of the next draw's total.
3. **Combines 36 models.** Models that score better gain more influence. A random baseline is included for comparison.
4. **Suggests numbers.** Produces 10 different suggestions per game.
5. **Learns daily.** Grades its earlier suggestions and updates itself after each new draw.

For full details, see the [product requirements document](PRD.md).

## Installation

You need Python 3 installed.

```bash
git clone https://github.com/segarnisanth-droid/Sri-Lanka-DLB-Lottery-Predictor.git
cd Sri-Lanka-DLB-Lottery-Predictor
pip install numpy pandas requests scipy
```

## Usage

```bash
python3 dlb_lottery.py            # adaptive predictor (recommended)
python3 dlb_lottery.py --fixed    # one fixed trend model, no learning
```

On Windows, use `python` instead of `python3` if needed. Run it once a day after the draws are published, and keep the `dlb_data/` folder, because it stores what the predictor has learned.

## Frequently asked questions

### Can this predict winning DLB lottery numbers?

No tool can reliably predict a random draw. This one suggests numbers based on recent trends and shows how its suggestions compare with random picks.

### What does the skill score mean?

A score of 0 means the predictor did no better than random. Above 0 is better and below 0 is worse. A long-run score around or slightly below 0 is expected.

### Is this an official DLB app?

No. It is an independent project. Always check results through DLB's official channels.

## Responsible play

Suggestions are for information and entertainment. Play only if you are of legal age, and never spend more than you can afford to lose.

## License

Released under the [MIT License](LICENSE).
