"""Recognize one known post-battle survey. No rating or submission actions."""
import re
import time

QUESTION = '您对刚刚进行的这场战斗满意度如何'


def survey_action(lines):
    """None for an unrelated screen; ambiguous survey always blocks other buttons."""
    labels = [(re.sub(r'\s+', '', text), point) for text, point in lines]
    questions = [p for text, p in labels if text.rstrip('？?') == QUESTION]
    if not questions:
        if any('满意度' in text and '战斗' in text for text, _ in labels):
            return 'unknown', None
        return None
    close = [p for text,p in labels if text == '关闭']
    if len(questions) == len(close) == 1 and close[0][1] > questions[0][1]:
        return 'dismiss_survey',close[0]
    return 'unknown',None


class SurveyDismissal:
    """One dismissal per post-battle transition; verify before every press."""
    def __init__(self):
        self.closed = False

    def observe(self, read, step, click, guard):
        lines = read(step)
        action = survey_action(lines)
        if action is None:
            return lines
        if self.closed or action[0] != 'dismiss_survey':
            raise RuntimeError('post-battle survey is still open or ambiguous')
        guard()
        if survey_action(read(step+'-survey-check')) != action:
            raise RuntimeError('survey changed before dismissal')
        click(action[1],before_press=guard)
        self.closed = True
        time.sleep(.5)
        lines = read(step+'-after-dismiss')
        if survey_action(lines) is not None:
            raise RuntimeError('survey still visible after dismissal')
        return lines
