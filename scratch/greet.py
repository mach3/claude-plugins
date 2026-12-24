import sys

GREETINGS = {"en": "Hello", "ja": "こんにちは"}


def greet(name, lang="en"):
    return f"{GREETINGS.get(lang, GREETINGS['en'])}, {name}"


if __name__ == "__main__":
    print(greet(sys.argv[1]))
