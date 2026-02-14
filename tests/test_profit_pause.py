from polymarket_bot.config import Settings
from polymarket_bot.review_gate.profit_pause import BotState, ReviewGate


class TestProfitTarget:
    def test_triggers_review(self):
        settings = Settings(profit_target=100.0, max_drawdown=50.0)
        gate = ReviewGate(settings)
        state = gate.check(total_pnl=101.0, drawdown=0.0)
        assert state == BotState.PROFIT_REVIEW

    def test_no_trigger_below_target(self):
        settings = Settings(profit_target=100.0, max_drawdown=50.0)
        gate = ReviewGate(settings)
        state = gate.check(total_pnl=50.0, drawdown=0.0)
        assert state == BotState.RUNNING


class TestContinueAfterReview:
    def test_resume_resets_to_running(self):
        settings = Settings(profit_target=100.0, max_drawdown=50.0)
        gate = ReviewGate(settings)
        gate.check(total_pnl=101.0, drawdown=0.0)
        assert gate.state == BotState.PROFIT_REVIEW
        gate.resume()
        assert gate.state == BotState.RUNNING


class TestMaxDrawdown:
    def test_kills_at_limit(self):
        settings = Settings(profit_target=100.0, max_drawdown=50.0)
        gate = ReviewGate(settings)
        state = gate.check(total_pnl=-10.0, drawdown=51.0)
        assert state == BotState.KILLED

    def test_killed_is_permanent(self):
        settings = Settings(profit_target=100.0, max_drawdown=50.0)
        gate = ReviewGate(settings)
        gate.check(total_pnl=-10.0, drawdown=51.0)
        gate.resume()
        assert gate.state == BotState.KILLED

    def test_not_killed_below_limit(self):
        settings = Settings(profit_target=100.0, max_drawdown=50.0)
        gate = ReviewGate(settings)
        state = gate.check(total_pnl=-10.0, drawdown=30.0)
        assert state == BotState.RUNNING


class TestPauseResume:
    def test_pause_and_resume(self):
        settings = Settings(profit_target=100.0, max_drawdown=50.0)
        gate = ReviewGate(settings)
        gate.pause()
        assert gate.state == BotState.PAUSED
        gate.resume()
        assert gate.state == BotState.RUNNING

    def test_stop(self):
        settings = Settings(profit_target=100.0, max_drawdown=50.0)
        gate = ReviewGate(settings)
        gate.stop()
        assert gate.state == BotState.STOPPED
        # stopped is terminal-ish
        state = gate.check(total_pnl=0, drawdown=0)
        assert state == BotState.STOPPED


class TestDrawdownTakesPriority:
    def test_drawdown_kills_even_at_profit(self):
        settings = Settings(profit_target=100.0, max_drawdown=50.0)
        gate = ReviewGate(settings)
        state = gate.check(total_pnl=120.0, drawdown=60.0)
        assert state == BotState.KILLED
