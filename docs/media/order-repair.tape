Output docs/media/order-repair.gif

Require python3

Set Shell bash
Set Theme "Catppuccin Mocha"
Set FontSize 20
Set FontFamily "Menlo"
Set Width 920
Set Height 432
Set Padding 24
Set Margin 10
Set MarginFill "#12121c"
Set BorderRadius 10
Set WindowBar Rings
Set Framerate 20
Set TypingSpeed 26ms
Set CursorBlink false

Hide
Type `unset PROMPT_COMMAND; export PS1='rollout-bench $ '; clear`
Enter
Sleep 350ms
Show
Sleep 300ms
Type "python3 docs/media/replay.py sql"
Sleep 200ms
Enter
Wait+Screen@12s /shortcuts scored zero/
Sleep 3s
