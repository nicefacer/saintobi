import os
import sys
import random
import argparse
import asyncio
import pandas as pd
from datetime import datetime, timedelta

sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import config
import profile_analyzer
import notification
import prematch_scraper
import news_researcher

async def main():
    parser = argparse.ArgumentParser(description="saint obi - Intelligent SportyBet Prediction Bot")
    parser.add_argument('--check', action='store_true', help="Scrape prematch, predict high-confidence outcomes, send to Telegram")
    parser.add_argument('--verify', action='store_true', help="Settle pending predictions by scraping actual match results")
    parser.add_argument('--loop', action='store_true', help="Run continuously: predict + settle + learn, forever")
    parser.add_argument('--monday-report', action='store_true', help="Generate and send weekly performance report")

    args = parser.parse_args()

    if not any(vars(args).values()):
        parser.print_help()
        print("\n[saint obi] No argument. Defaulting to --check.")
        args.check = True

    if args.check:
        print("\n=================== PREDICTION CYCLE ===================")
        await news_researcher.verify_and_learn_results()
        await prematch_scraper.scrape_and_predict()
        print("=================== CYCLE COMPLETE ===================")

    if args.verify:
        print("\n=================== SETTLEMENT CHECK ===================")
        await news_researcher.verify_and_learn_results()
        print("=================== SETTLEMENT DONE ===================")

    if args.monday_report:
        print("\n=================== MONDAY REPORT ===================")
        _generate_report()
        print("=================== REPORT DONE ===================")

    if args.loop:
        print("\n=================== DAEMON MODE ===================")
        print("[saint obi] Running forever. Predict → Settle → Learn → Repeat.")
        last_prediction_hour = -1
        while True:
            now = datetime.now()

            # Check/pre-settle pending predictions every cycle
            await news_researcher.verify_and_learn_results()

            # Run prediction cycle once per hour
            if now.minute < 5 and last_prediction_hour != now.hour:
                print(f"\n>>> HOURLY PREDICTION RUN @ {now.strftime('%Y-%m-%d %H:%M')} <<<")
                await prematch_scraper.scrape_and_predict()
                last_prediction_hour = now.hour

            # Monday report at 9 AM
            if now.weekday() == 0 and now.hour == 9 and now.minute == 0:
                _generate_report()

            await asyncio.sleep(random.uniform(config.LOOP_SLEEP_MIN, config.LOOP_SLEEP_MAX))

def _generate_report():
    """Generate and send weekly report."""
    print("\n[saint obi] Weekly report...")
    pending_path = prematch_scraper.PREDICTIONS_PENDING_PATH
    total_preds = 0
    correct = 0
    wrong = 0
    pending = 0

    if os.path.exists(pending_path):
        try:
            df = pd.read_csv(pending_path)
            seven_days_ago = datetime.now() - timedelta(days=7)
            df['KICKOFF_DT'] = pd.to_datetime(df['KICKOFF_DATETIME'], errors='coerce')
            recent = df[df['KICKOFF_DT'] >= seven_days_ago] if 'KICKOFF_DT' in df.columns else df
            total_preds = len(recent)
            status_counts = recent['STATUS'].value_counts()
            correct = status_counts.get('Correct', 0)
            wrong = status_counts.get('Wrong', 0)
            pending = status_counts.get('Pending', 0)
        except:
            pass

    win_profiles = len(profile_analyzer.load_profiles(won=True))
    lose_profiles = len(profile_analyzer.load_profiles(won=False))

    msg = (
        f"🔵 *saint obi Weekly Report* 🔵\n"
        f"📅 {datetime.now().strftime('%Y-%m-%d')}\n\n"
        f"📊 *Predictions (7d)*\n"
        f"Total: {total_preds}\n"
        f"Correct: {correct}\n"
        f"Wrong: {wrong}\n"
        f"Pending: {pending}\n"
        f"Rate: {correct/(correct+wrong)*100 if (correct+wrong) > 0 else 0:.1f}%\n\n"
        f"🧠 *Knowledge Base*\n"
        f"Winning profiles: {win_profiles}\n"
        f"Losing traps: {lose_profiles}"
    )
    notification.send_notification(msg)
    print("[saint obi] Report sent.")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n[saint obi] Stopped.")
