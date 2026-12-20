import os
bind = f"0.0.0.0:{os.environ.get('PORT', '5000')}"
workers = 1      # one worker keeps rate limits accurate
threads = 4      # handles several people at once
timeout = 150    # image generation can take a while
