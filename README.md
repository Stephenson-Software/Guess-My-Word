# Guess-My-Word

[![Play in your browser](https://img.shields.io/badge/Play-in%20your%20browser-2ea44f)](https://danielstephenson.dev/play/guess-my-word)

You must attempt to guess which word is the correct one. The list of possible words is shown before every guess, but a guess doesn't have to be one of them: any four characters are scored the same way. When giving your guess, you're told how many characters of your guess are the correct character in the correct position. Whitespace before or after a guess (spaces, tabs, or a Windows `\r\n` line ending in piped input) is ignored. A guess that isn't four characters long, or that can't be read as text, costs one guess, and you have five guesses in total. Guesses are not case-sensitive, so `dice` and `DICE` are treated the same. An accented letter that has a single-character form, such as `É` or `Í`, counts as one character whether it was typed as that character or as a letter followed by a combining accent. A combination with no single-character form, such as `Q` with an acute accent, counts as two characters.

## Usage
Run the game from the repository root with Python 3. There are no third-party dependencies — only the standard library is used.
```
python3 src/guessMyWord.py
```
Ending input (Ctrl-D, the end of piped input, or a closed standard stream) or pressing Ctrl-C ends the game early and reveals the word. If whatever is reading the game's output stops reading (for example `head`, or quitting `less`), the game ends quietly. If its output can't be written for any other reason, such as a full disk, or its input can't be read, such as a network connection that is reset, the game stops with a one-line error and exit status 1.

## Play in your browser
The same game runs in a browser tab under [tak](https://github.com/Stephenson-Software/tak)'s console runtime (Python via Pyodide): https://guess-my-word.play.danielstephenson.dev, listed with the rest at [danielstephenson.dev/play](https://danielstephenson.dev/play). On arcade, the game also tells the page how far a player got, which arcade counts without saying who: `first-guess`, `game-finished` and `word-found`. To build and serve it locally (needs `tak` installed):
```
python3 web/build_zip.py
python3 -c "from tak.web.serve import main; main(root='.', title='Guess My Word')"
```
Pushes to `master` deploy it to [arcade](https://github.com/Stephenson-Software/arcade) (`.github/workflows/browser.yml`).

## Testing
The test suite uses the standard library's `unittest` module and is run from the repository root.
```
python3 -m unittest discover -s tests -t .
```

## Support
You can find the support discord server [here](https://discord.gg/49J4RHQxhy).

## Authors and acknowledgement
### Developers
Name | Main Contributions
------------ | -------------
Daniel Stephenson | Creator

## License
This project is licensed under the Stephenson Software Non-Commercial License (Stephenson-NC). See [LICENSE](LICENSE) for the full terms.
