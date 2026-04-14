# routine_planner.py

import datetime

def generate_routine(days_left, topics, include_dates=True):
    """
    Generate a study routine for the given number of days and topics.
    Returns a list of strings (one per day).
    """
    routine = []
    for i in range(days_left):
        date = (datetime.date.today() + datetime.timedelta(days=i)).strftime("%d %b %Y")
        topic = topics[i % len(topics)]
        if include_dates:
            routine.append(f"📅 {date} → Study: {topic}")
        else:
            routine.append(f"Day {i+1} → Study: {topic}")
    return routine
