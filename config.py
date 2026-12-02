LOCATIONS = ["Nav", "Willage", "DCT", "Brittain"]
CHECK_IN_DURATION_SECONDS = 3600  # how long a check-in lasts after arrival
STATE_FILE = "swipe_state.json"
PING_COOLDOWN_SECONDS = 60
EXPIRY_CHECK_INTERVAL_SECONDS = 60
TIMEZONE = "America/New_York"
PING_UPCOMING_WINDOW_SECONDS = 1800  # ping people arriving within 30 min
REQUEST_GRACE_SECONDS = 3600  # requests stay listed this long after their time
SCHEDULE_DAYS_AHEAD = 7
PANEL_REFRESH_EVERY_N_TICKS = 5  # keep relative times / upcoming->here-now fresh
ROTATE_PERSONALITIES = False  # True = cycle personalities every 1-4 days
FIXED_PERSONALITY = "default"  # used while rotation is off
LEADERBOARD_SEASON = "Fall 2026"
