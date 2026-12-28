"""Reading a comment and writing a short, varied answer.

Before the answer is revealed every guess gets the same kind of reply, right or wrong, so nothing leaks.
"""
import re

NUM_WORDS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8,
             'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12}
_NUM = re.compile(r'(?<![\w.,:/+$€£@\-])#?(\d{1,2})(?![\w%/])(?![.,:]\d)')
_UNIT_AFTER = re.compile(r'\s*(times?|tries|try|secs?|seconds?|mins?|minutes?|hours?|hrs?|days?|weeks?|months?|years?|yrs?|yo|views?|likes?|'
                         r'people|guys|of us|more|levels?|lvl|videos?|am|pm)\b')
_WORD_BEFORE = re.compile(r"(level|lvl|part|pt|day|round|top|age|aged|video|ep|episode|take|attempt|try|im|i'm|i am|at|only|like|in|after|for)\s*#?$")
_SPAM = re.compile(r'https?:|www\.|\.com\b|\.net\b|\.io\b|\bdm\b|\bpromo|check (out )?my|follow (me|back)|f4f|l4l|crypto|bitcoin|giveaway|'
                   r'\bearn\b|telegram|whatsapp|onlyfans|\bsub(scribe)? to my|free followers|click (the )?link|my (page|profile|channel)')
_BAD = re.compile(r'\b(fuck\w*|shit\w*|bitch\w*|stupid|dumb|idiot\w*|trash|garbage|sucks?|hate|kys|ugly|boring|cringe|fake|scam\w*|'
                  r'bots?|ai|slop|stolen|stole|repost\w*|clickbait|rigged|wtf|stfu|loser|lame|mid)\b')
_ASK = re.compile(r"(what'?s|what is|whats|where'?s|where is|wheres|which( one)?|tell (me|us)|show (me|us)|reveal|give (me|us)).{0,30}"
                  r"(answer|it\b|number|one\b|he\b|she\b)|\banswer\s*(pls|plz|please|\?+|now)|^(the )?answer\??$|when.{0,25}(answer|reveal)|"
                  r"can'?t wait|waiting for the answer|\bcevap\b|respuesta|resposta|réponse|antwort|ответ")
_POSITION = re.compile(r'\b(top|bottom|left|right|middle|center|centre|corner|row|column|first|second|third|last)\b')
_EASY = re.compile(r'\b(easy|ez|simple|eazy)\b|piece of cake|light work|too slow|no problem')
_HARD = re.compile(r"\bhard\b|harder|hardest|\blost\b|impossible|too fast|so fast|way too fast|my eyes|dizzy|gave up|give up|giving up|confus|"
                   r"can'?t|cannot|couldn'?t|difficult|tricky|headache|brain hurts|no way|unfair|bruh|i blinked|blinked|what just happened")
_IDEA = re.compile(r"\b(do|make|try)\b.{0,30}\b(one|video|animal|character|version|with|a|an)\b|can you (do|make)|you should|next time|\bidea\b|"
                   r"suggest|request|please (do|make)|we need|i want (a|an|to see)")
_CUTE = re.compile(r"cute|adorable|love|aww+|sweet|so good|amazing|awesome|\bbest\b|\bnice\b|\bcool\b|great|beautiful|precious|\bomg\b|i like|"
                   r"\bfun\b|funny|\blol\b|lmao|haha|good (one|job)|\bfire\b|\bgoat\b|kawaii|bonito|lindo|linda|güzel|tatlı|mignon|süß")
_POSITIVE = set('😍🥰❤♥💕💖💗💓💞💘😂🤣😭🥹👏🔥💯😊😁😄😆🙌👍✨😻💛💚💙💜🧡🤍🖤🤩😎🥺😅👀🫶🎉😀🙂☺🤗😇💪🙏')
_NEGATIVE = set('😡🤬👎🤮💩🖕😒🙄😤👿')


def _clean(text):
    t = (text or '').replace('️', '').replace('⃣', '').replace('‍', '').replace('🔟', ' 10 ')
    return re.sub(r'\s+', ' ', t).strip().lower()


def guesses(text, top=12):
    """The cell numbers (1..top; 12 for the shell games, 25 for the big cup grids) a comment names, in order, without duplicates."""
    t = _clean(text)
    out = []
    for m in _NUM.finditer(t):
        n = int(m.group(1))
        if not 1 <= n <= top:
            continue
        if _UNIT_AFTER.match(t, m.end()) or _WORD_BEFORE.search(t[:m.start()].rstrip()):
            continue
        if n not in out:
            out.append(n)
    if not out and len(t.split()) <= 4:
        for w in re.findall(r'[a-z]+', t):
            if w in NUM_WORDS and NUM_WORDS[w] not in out:
                out.append(NUM_WORDS[w])
    return out


def classify(text, top=12):
    """(kind, number) or None when the comment is better left alone. top = the highest number on that video."""
    t = _clean(text)
    if not t or len(t) > 220:
        return None
    if _SPAM.search(t) or _BAD.search(t):
        return None
    t = re.sub(r'@[\w.]+', ' ', t).strip()        # tagging a friend is not addressed to us
    if not t:
        return None
    nums = guesses(t, top)
    if _ASK.search(t) and not nums:
        return ('ask', None)
    if nums:
        return ('guess', nums[0] if len(nums) == 1 else None)
    letters = [ch for ch in t if ch.isalnum()]
    if not letters:
        marks = set(t)
        if marks & _NEGATIVE:
            return None
        return ('cute', None) if marks & _POSITIVE else None
    if _EASY.search(t):
        return ('easy', None)
    if _HARD.search(t):
        return ('hard', None)
    if _POSITION.search(t) and len(t.split()) <= 6:
        return ('guess', None)
    if _IDEA.search(t):
        return ('idea', None)
    if _CUTE.search(t) or set(t) & _POSITIVE:
        return ('cute', None)
    return None


# ---- replies: opener + closer, picked so that the same sentence does not come back soon ----
GUESS_OPEN = ['Locked in 🔒', 'Bold guess 👀', 'Ooh, saving this one 📌', 'Noted 📝', 'Interesting pick 🤔', 'Brave choice 😏',
              'Okay okay 👀', 'Confident! 😎', "Hmm, we'll see 🤫", 'Final answer? 👀', 'Writing that down 📝', 'Love the confidence 😎',
              'Guess received 📬', 'Locked in! 🔐', 'Your guess is in ✅', 'Ooh, interesting 👀', 'Saved your guess 💾', 'No take-backs 😏',
              'You sound sure 😎', 'Hmm 🤔 could be!', 'Alright, locked 🔒', 'Guess noted ✍️', 'In the books 📖', 'Sealed 🔏',
              'Quick eyes? 👁️ We will see', 'Okay, I see you 👀', 'That was fast ⚡']
ASK_OPEN = ['No spoilers yet 🤐', 'Patience 😏', 'Not yet 👀', 'Soon! ⏳', "Can't tell you yet 🤫", 'Good things take time 😏']
WAIT_CTA = ["Answer drops {when}, follow so you don't miss it 👀", 'Follow to see if you were right, the answer drops {when}!',
            'The reveal comes {when}. Follow so you catch it 👀', 'Follow and check back, the answer comes {when}!',
            "We'll find out {when}. Follow so you don't miss it!", 'Follow for the answer, it drops {when} 👀',
            'The answer lands {when}. Follow to see it!', 'Follow so you see the reveal {when}!',
            'Answer comes {when}, follow to find out 👀']
WAIT_PLAIN = ['Answer drops {when} 👀', "We'll see {when}!", 'The reveal comes {when} 🤐', 'Check back {when} 👀',
              'Answer comes {when}!', 'Find out {when} 👀']
POOLS = {
    'easy': (['Too easy? 😏', 'Big talk 😏', 'Okay genius 🧠', 'Easy mode for you, huh 😏', 'Sharp eyes 👁️'],
             ['Follow for more, they get way harder!', "Try the next one, follow so you don't miss it!", 'Follow and prove it on the next level!',
              'Follow, the next one is harder 😈'],
             ['They get way harder 😈', 'Wait for the next one 😈']),
    'hard': (['Same here 😭', "It's tricky, right? 😅", "Don't give up! 💪", "This one's a real brain-burner 😅", 'Even we get lost sometimes 😭',
              'Your eyes will get faster 👀'],
             ["Follow for more, you'll get the next one!", 'Follow and train your eyes with us 👀', 'Follow for a new one every day',
              'Follow and try again tomorrow!'],
             ["You'll get the next one!", 'New one every day 👀']),
    'cute': (['Thank you 🥹', 'Aww 🥹 Glad you like it!', 'Thanks! 💛', "You're the best 🥹", 'That made our day 💛', 'Appreciate it 🙏'],
             ['Follow for a new one every day!', 'Follow for more cute puzzles', "More coming every day, follow so you don't miss them",
              'Follow for more 👀'],
             ['More coming every day!', 'New puzzle tomorrow 👀']),
    'idea': (['Ooh, great idea 👀', 'Adding it to the list 📝', 'Love that idea 💡', 'Noted! 📝', 'That could be fun 👀'],
             ['Follow so you see it when it drops!', 'Follow to catch it!', 'Follow and it might be next!'],
             ['It might be next!', 'Stay tuned 👀']),
    'right': (['You got it! 🎉', 'Eagle eyes 🦅', "Correct! 🏆 You're a Shuffle Master.", 'Nailed it! 🎯', 'Yes! #{n} it was ✅',
               "Sharp eyes 👁️ That's right!"],
              ['Follow for the next one 👀', 'Follow and try the next one!', 'Follow for more'],
              ['See you on the next one 👀', 'Next one drops soon 👀']),
    'wrong': (['So close 😭', 'Ahh, almost! 😅', 'It was a tricky one 😈', 'Not this time 😅 It was #{n}!', 'Tough one! It was #{n} 👀',
               'So close! #{n} was the one 😭'],
              ['Follow and get the next one!', 'Follow for a rematch tomorrow', 'Follow and try again!'],
              ['Rematch tomorrow 👀', "You'll get the next one!"]),
    'told': (['It was #{n} ✅', "Answer's out: #{n} ✅", '#{n} was the one ✅', 'The answer was #{n} ✅'],
             ['Follow for the next one 👀', 'Follow for more!', 'Follow and try the next one!'],
             ['Next one drops soon 👀', 'Did you get it? 👀']),
}


def when_phrase(hours_left):
    if hours_left >= 36:
        return 'in 48h'
    if hours_left >= 12:
        return 'tomorrow'
    if hours_left >= 1.5:
        return 'in a few hours'
    return 'very soon'


def reply(kind, revealed, answer, hours_left, rng, recent, cta_ratio=0.8):
    """Text for one reply, or None if this comment should be skipped."""
    name, number = kind
    if name in ('guess', 'ask') and not revealed:
        openers = GUESS_OPEN if name == 'guess' else ASK_OPEN
        with_cta, plain = WAIT_CTA, WAIT_PLAIN
    else:
        if name == 'guess':
            if number is None or not answer:
                return None
            name = 'right' if number == answer else 'wrong'
        elif name == 'ask':
            if not answer:
                return None
            name = 'told'
        openers, with_cta, plain = POOLS[name]
    closers = with_cta if rng.random() < cta_ratio else plain
    texts = [(o + ' ' + c).format(when=when_phrase(hours_left), n=answer) for o in openers for c in closers]
    rng.shuffle(texts)
    for text in texts:
        if text not in recent:
            return text
    # every sentence of this kind was used lately: take the one whose last use is furthest back
    last_use = {t: i for i, t in enumerate(recent)}
    return min(texts, key=lambda t: last_use.get(t, -1))
