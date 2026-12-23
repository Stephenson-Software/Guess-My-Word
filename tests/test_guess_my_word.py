import contextlib
import io
import os
import select
import signal
import socket
import struct
import subprocess
import sys
import unittest
from unittest.mock import patch

SRC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")
sys.path.insert(0, SRC_DIR)

import guessMyWord


def playGame(guesses, wordIndex=0):
	"""Run one game with scripted input and a fixed word, returning printed output."""
	game = guessMyWord.GuessMyWord()
	buffer = io.StringIO()
	with patch("guessMyWord.randint", return_value=wordIndex):
		with patch("builtins.input", side_effect=guesses):
			with contextlib.redirect_stdout(buffer):
				game.run()
	return buffer.getvalue()


def runScript(stdin, environment=None):
	"""Run src/guessMyWord.py as a script with the given stdin bytes, returning its output."""
	result = subprocess.run(
		[sys.executable, "-B", os.path.join(SRC_DIR, "guessMyWord.py")],
		input=stdin,
		stdout=subprocess.PIPE,
		stderr=subprocess.PIPE,
		env=environment,
		timeout=30,
	)
	if result.returncode != 0 or result.stderr:
		raise AssertionError("script failed: " + result.stderr.decode())
	return result.stdout.decode()


def revealedWord(output):
	"""Return the word named by the closing 'The word was' line."""
	lastLine = output.rstrip().rpartition("\n")[2]
	if not lastLine.startswith("The word was "):
		raise AssertionError("no closing 'The word was' line: " + repr(lastLine))
	return lastLine[len("The word was "):]


# @author Daniel McCoy Stephenson
# @since August 2026
class TestGuessMyWord(unittest.TestCase):
	def test_import_does_not_start_game(self):
		"""Importing the module defines the class without entering run() (issue #10)."""
		environment = dict(os.environ)
		environment["PYTHONPATH"] = SRC_DIR
		result = subprocess.run(
			[sys.executable, "-c", "import guessMyWord"],
			stdin=subprocess.DEVNULL,
			stdout=subprocess.PIPE,
			stderr=subprocess.PIPE,
			env=environment,
			timeout=30,
		)
		self.assertEqual(result.returncode, 0, result.stderr.decode())
		self.assertEqual(result.stdout.decode(), "")

	def test_script_plays_to_completion_from_piped_input(self):
		"""Running src/guessMyWord.py as a script, the entry point the README, the VS
		Code launch config and the browser bundle all use, plays a whole game through
		the real input(): five wrong-length guesses end it with the word revealed."""
		output = runScript(b"AB\n" * 5)
		self.assertEqual(output.count("That isn't four characters long!"), 5)
		self.assertIn(revealedWord(output), guessMyWord.GuessMyWord().words)

	def test_script_ends_cleanly_on_empty_input(self):
		"""With no input at all, the real input() hits end-of-file on the first prompt
		and the script exits normally with the word revealed, without a traceback."""
		output = runScript(b"")
		self.assertNotIn("That isn't four characters long!", output)
		self.assertIn(revealedWord(output), guessMyWord.GuessMyWord().words)

	@unittest.skipUnless(hasattr(os, "fork"), "needs preexec_fn to start the script with a stream closed")
	def test_script_ends_cleanly_with_a_standard_stream_closed(self):
		"""Regression guard for issue #59: input() raises RuntimeError when a standard stream
		was closed at startup. The script ends as it does at end of input, exiting normally.
		Each stream is closed in the child after subprocess has set up its pipes."""
		for name, descriptor in (("stdin", 0), ("stdout", 1), ("stderr", 2)):
			with self.subTest(stream=name):
				result = subprocess.run(
					[sys.executable, "-B", os.path.join(SRC_DIR, "guessMyWord.py")],
					stdin=subprocess.DEVNULL,
					stdout=subprocess.PIPE,
					stderr=subprocess.PIPE,
					preexec_fn=lambda: os.close(descriptor),
					timeout=30,
				)
				self.assertEqual(result.returncode, 0, result.stderr.decode())
				self.assertEqual(result.stderr, b"")
				if name != "stdout":
					self.assertIn(revealedWord(result.stdout.decode()), guessMyWord.GuessMyWord().words)

	def test_script_exits_quietly_when_output_reader_is_gone(self):
		"""Regression guard for issue #60: a reader that stops reading is not an error, so the
		script exits normally and prints nothing to stderr. Buffered, the failure only appears
		when stdout is flushed at the end of the game; with -u, a print() inside run() raises.
		The read end is closed up front, so no timing is involved."""
		for flags in ([], ["-u"]):
			with self.subTest(flags=flags):
				readEnd, writeEnd = os.pipe()
				os.close(readEnd)
				try:
					result = subprocess.run(
						[sys.executable, "-B"] + flags + [os.path.join(SRC_DIR, "guessMyWord.py")],
						input=b"QQQQ\n" * 5,
						stdout=writeEnd,
						stderr=subprocess.PIPE,
						timeout=30,
					)
				finally:
					os.close(writeEnd)
				self.assertEqual(result.returncode, 0, result.stderr.decode())
				self.assertEqual(result.stderr, b"")

	@unittest.skipUnless(os.path.exists("/dev/full"), "needs /dev/full to make every write fail")
	def test_script_reports_a_failed_write_in_one_line(self):
		"""Regression guard for issue #66: output lost to a full disk is a real failure, so the
		script exits with status 1 and a single line on stderr, with no traceback and no second
		message from the flush at shutdown. Buffered, the write fails at the final flush; with
		-u, a print() inside run() raises."""
		for flags in ([], ["-u"]):
			with self.subTest(flags=flags):
				with open("/dev/full", "wb") as full:
					result = subprocess.run(
						[sys.executable, "-B"] + flags + [os.path.join(SRC_DIR, "guessMyWord.py")],
						input=b"QQQQ\n" * 5,
						stdout=full,
						stderr=subprocess.PIPE,
						timeout=30,
					)
				self.assertEqual(result.returncode, 1, result.stderr.decode())
				self.assertEqual(result.stderr, b"guessMyWord.py: No space left on device\n")

	@unittest.skipUnless(os.name == "posix", "needs a socket to stand in for stdin")
	def test_script_reports_a_failed_read_in_one_line(self):
		"""Regression guard for issue #70: input that can't be read is a real failure, like
		output that can't be written, so the script exits with status 1 and a single line on
		stderr instead of a traceback. stdin is a TCP connection whose other end was closed
		with SO_LINGER 0, which resets it, as when a client of a networked game drops; the
		first read then fails with ECONNRESET."""
		for flags in ([], ["-u"]):
			with self.subTest(flags=flags):
				with socket.socket() as listener:
					listener.bind(("127.0.0.1", 0))
					listener.listen(1)
					with socket.create_connection(listener.getsockname()) as client:
						server = listener.accept()[0]
						server.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
						server.close()
						result = subprocess.run(
							[sys.executable, "-B"] + flags + [os.path.join(SRC_DIR, "guessMyWord.py")],
							stdin=client.fileno(),
							stdout=subprocess.PIPE,
							stderr=subprocess.PIPE,
							timeout=30,
						)
				self.assertEqual(result.returncode, 1, result.stderr.decode())
				self.assertEqual(result.stderr, b"guessMyWord.py: Connection reset by peer\n")

	@unittest.skipUnless(os.name == "posix", "needs SIGINT to stand in for Ctrl-C")
	def test_script_ends_cleanly_on_a_real_interrupt(self):
		"""A real SIGINT at the prompt, as Ctrl-C sends, ends the game like end of input:
		the word is revealed, the exit status is 0 and nothing reaches stderr. The signal is
		sent only once the prompt has been read back, and everything after input() prints
		the prompt is inside the try that catches KeyboardInterrupt, so no timing is involved."""
		process = subprocess.Popen(
			[sys.executable, "-B", "-u", os.path.join(SRC_DIR, "guessMyWord.py")],
			stdin=subprocess.PIPE,
			stdout=subprocess.PIPE,
			stderr=subprocess.PIPE,
		)
		try:
			shown = b""
			while not shown.endswith(b"\n> "):
				ready = select.select([process.stdout], [], [], 30)[0]
				chunk = os.read(process.stdout.fileno(), 1) if ready else b""
				if not chunk:
					self.fail("no guess prompt before the interrupt: " + repr(shown))
				shown += chunk
			process.send_signal(signal.SIGINT)
			output, errors = process.communicate(timeout=30)
		finally:
			if process.poll() is None:
				process.kill()
				process.communicate()
		self.assertEqual(process.returncode, 0, errors.decode())
		self.assertEqual(errors, b"")
		self.assertIn(revealedWord((shown + output).decode()), guessMyWord.GuessMyWord().words)

	def test_script_survives_undecodable_input(self):
		"""Regression guard for issue #53: byte 0xFF is not valid UTF-8, so reading it through
		the real input() must not raise even where stdin is strict by default. The script
		exits normally with the word revealed instead of ending in a traceback."""
		environment = dict(os.environ)
		environment["PYTHONIOENCODING"] = "utf-8:strict"
		output = runScript(b"\xff\n", environment)
		self.assertEqual(output.count("That isn't four characters long!"), 1)
		self.assertIn(revealedWord(output), guessMyWord.GuessMyWord().words)

	def test_script_keeps_lines_piped_around_undecodable_input(self):
		"""Regression guard for issue #57: an undecodable line costs only its own guess. A
		strict decoder would fail on the whole buffered chunk and lose the valid lines before
		and after it, ending the game at the second prompt. 'QQQQ' is in no word, so it can
		only ever be scored as zero matches."""
		environment = dict(os.environ)
		environment["PYTHONIOENCODING"] = "utf-8:strict"
		output = runScript(b"QQQQ\n\xff\nQQQQ\nQQQQ\nQQQQ\n", environment)
		self.assertEqual(output.count("That isn't four characters long!"), 1)
		self.assertEqual(output.count("That had 0 characters in common."), 4)
		self.assertEqual(output.count("Make your guess."), 5)
		self.assertIn(revealedWord(output), guessMyWord.GuessMyWord().words)

	def test_script_does_not_score_undecodable_four_byte_line(self):
		"""Regression guard for issue #57: a four-byte line holding an undecodable byte can't
		be read as text, so it costs one guess under either decoder instead of being scored
		as four characters where stdin decodes with surrogateescape."""
		for errors in ("strict", "surrogateescape"):
			with self.subTest(errors=errors):
				environment = dict(os.environ)
				environment["PYTHONIOENCODING"] = "utf-8:" + errors
				output = runScript(b"\xffQQQ\n", environment)
				self.assertEqual(output.count("That isn't four characters long!"), 1)
				self.assertNotIn("in common", output)
				self.assertIn(revealedWord(output), guessMyWord.GuessMyWord().words)

	def test_script_ignores_crlf_and_tabs_around_a_guess(self):
		"""Regression guard for issue #68: the real input() keeps the carriage return of a
		Windows line ending ('QQQQ\\r'), so a guesses file saved with CRLF, or one padded with
		tabs, relies on all surrounding whitespace being stripped, not only spaces. Each line
		is scored as four characters instead of costing a guess for its length. 'QQQQ' is in
		no word, so it can only ever be scored as zero matches."""
		output = runScript(b"QQQQ\r\n" * 3 + b"\tQQQQ\t\r\n" * 2)
		self.assertNotIn("That isn't four characters long!", output)
		self.assertEqual(output.count("That had 0 characters in common."), 5)
		self.assertIn(revealedWord(output), guessMyWord.GuessMyWord().words)

	def test_constructor_sets_five_guesses(self):
		self.assertEqual(guessMyWord.GuessMyWord().guesses, 5)

	def test_every_word_is_four_uppercase_characters(self):
		"""len(guess) != 4 and the character comparison both depend on this invariant."""
		for word in guessMyWord.GuessMyWord().words:
			self.assertEqual(len(word), 4, word)
			self.assertEqual(word, word.upper(), word)

	def test_word_list_is_not_empty(self):
		self.assertGreater(len(guessMyWord.GuessMyWord().words), 0)

	def test_word_list_has_no_duplicates(self):
		"""The word is drawn by index, so a repeated entry would be drawn twice as often as
		the others and would be shown twice in the list printed before every guess."""
		words = guessMyWord.GuessMyWord().words
		repeated = sorted({word for word in words if words.count(word) > 1})
		self.assertEqual(repeated, [])

	def test_word_draw_reaches_first_and_last_word(self):
		"""The word is drawn with randint, whose bounds are both inclusive: its lowest
		and highest values pick the first and last words rather than indexing past the
		end of the list."""
		words = guessMyWord.GuessMyWord().words
		for bound, expected in ((min, words[0]), (max, words[-1])):
			with self.subTest(expected=expected):
				buffer = io.StringIO()
				with patch("guessMyWord.randint", side_effect=bound):
					with patch("builtins.input", side_effect=[EOFError()]):
						with contextlib.redirect_stdout(buffer):
							guessMyWord.GuessMyWord().run()
				self.assertEqual(revealedWord(buffer.getvalue()), expected)

	def test_word_list_is_shown_before_every_guess(self):
		"""'The word can be any of these.' is followed by the candidate words on every
		turn, so the list the player picks from is printed once per prompt, after the
		turn header and before the guess is scored."""
		words = guessMyWord.GuessMyWord().words
		output = playGame(["FOUR", "LIKE", "DOOR", "WHAT", "COKE"])
		self.assertEqual(output.count(str(words)), 5)
		for turn in output.split("The word can be any of these.")[1:]:
			self.assertIn(str(words), turn.partition("in common.")[0])

	def test_off_list_guess_is_scored_and_costs_one_guess(self):
		"""A four-character guess that is not in the word list is still accepted: 'DUCK'
		is scored positionally against 'DICE' (the 'D' and 'C') and costs one guess."""
		self.assertNotIn("DUCK", guessMyWord.GuessMyWord().words)
		output = playGame(["DUCK", "DICE"])
		self.assertIn("That had 2 characters in common.", output)
		self.assertIn("You have 4 guesses.", output)
		self.assertIn("You got the word! It was DICE", output)

	def test_no_matching_characters_reports_zero(self):
		output = playGame(["FOUR"] * 5)
		self.assertIn("That had 0 characters in common.", output)

	def test_exact_guess_wins(self):
		"""Regression guard for issue #6: the accumulated count reaches 4 on the exact
		word, which takes the win branch."""
		output = playGame(["DICE"] * 5)
		self.assertIn("You got the word! It was DICE", output)
		self.assertNotIn("The word was DICE", output)

	def test_win_is_announced_rather_than_scored(self):
		"""Four matches take the win branch instead of the score branch: the exact word is
		announced as the last line of output, with no 'That had 4 characters in common.'
		line reported for it, while the miss before it is still scored."""
		output = playGame(["FOUR", "DICE"])
		self.assertEqual(output.count("in common."), 1)
		self.assertIn("That had 0 characters in common.", output)
		self.assertNotIn("That had 4", output)
		self.assertEqual(output.rstrip().rpartition("\n")[2], "You got the word! It was DICE")

	def test_partial_match_accumulates_beyond_one(self):
		"""Regression guard for issue #6: 'LIKE' shares the positional 'I' and 'E' with
		'DICE', so two matches must be reported rather than the overwritten one."""
		output = playGame(["LIKE"] * 5)
		self.assertIn("That had 2 characters in common.", output)

	def test_anagram_scores_zero_because_scoring_is_positional(self):
		"""Regression guard for issue #17: 'ECID' holds every letter of 'DICE' but none in
		its position, so it scores 0 rather than the 4 a letter-overlap count would give."""
		output = playGame(["ECID"] * 5)
		self.assertIn("That had 0 characters in common.", output)
		self.assertNotIn("You got the word!", output)

	def test_repeated_letter_counts_only_positional_match(self):
		"""'EEEE' matches 'DICE' only at the last position, so it scores 1 rather than
		counting the 'E' once per repetition."""
		output = playGame(["EEEE"] * 5)
		self.assertIn("That had 1 character in common.", output)

	def test_single_match_uses_singular_noun(self):
		"""Regression guard for issue #27: 'DOOR' shares only the positional 'D' with
		'DICE', so the count reads '1 character' rather than '1 characters'."""
		output = playGame(["DOOR"] * 5)
		self.assertIn("That had 1 character in common.", output)
		self.assertNotIn("1 characters", output)

	def test_last_guess_uses_singular_noun(self):
		"""Regression guard for issue #27: the final turn reads '1 guess' rather than
		'1 guesses', while earlier turns keep the plural."""
		output = playGame(["FOUR"] * 5)
		self.assertIn("You have 1 guess.", output)
		self.assertIn("You have 2 guesses.", output)
		self.assertNotIn("1 guesses", output)

	def test_turn_header_counts_down_from_five(self):
		"""The README promises five guesses in total: the first turn header shows 5, and
		each scored miss lowers the next header by exactly one, down to 1."""
		output = playGame(["FOUR", "LIKE", "DOOR", "WHAT", "COKE"])
		headers = [line for line in output.splitlines() if line.startswith("The word can be any of these.")]
		self.assertEqual(headers, [
			"The word can be any of these. Make your guess. You have 5 guesses.",
			"The word can be any of these. Make your guess. You have 4 guesses.",
			"The word can be any of these. Make your guess. You have 3 guesses.",
			"The word can be any of these. Make your guess. You have 2 guesses.",
			"The word can be any of these. Make your guess. You have 1 guess.",
		])

	def test_wrong_length_guess_costs_one_guess(self):
		"""Regression guard for issue #7: a short guess costs exactly one guess rather
		than ending the run, so the remaining turns stay playable."""
		output = playGame(["AB", "DICE"])
		self.assertIn("That isn't four characters long!", output)
		self.assertIn("You have 4 guesses.", output)
		self.assertIn("You got the word! It was DICE", output)
		self.assertNotIn("The word was DICE", output)

	def test_over_long_guess_costs_one_guess(self):
		"""A guess longer than four characters is the wrong length too: 'DICES' begins with
		'DICE' but costs one guess rather than being scored on its first four characters
		and winning, and the next prompt still accepts the word."""
		output = playGame(["DICES", "DICE"])
		self.assertIn("That isn't four characters long!", output)
		self.assertIn("You have 4 guesses.", output)
		self.assertEqual(output.count("Make your guess."), 2)
		self.assertNotIn("in common", output)
		self.assertIn("You got the word! It was DICE", output)

	def test_lowercase_guess_wins(self):
		"""Regression guard for issue #8: the guess is upper-cased before comparison, so
		a lowercase spelling of the word wins rather than scoring zero."""
		output = playGame(["dice"] * 5)
		self.assertIn("You got the word! It was DICE", output)
		self.assertNotIn("That had 0 characters in common.", output)

	def test_mixed_case_partial_match_is_scored(self):
		"""Regression guard for issue #8: 'LiKe' shares the positional 'i' and 'e' with
		'DICE' only once normalized, so two matches are reported rather than zero."""
		output = playGame(["LiKe"] * 5)
		self.assertIn("That had 2 characters in common.", output)

	def test_whitespace_padded_guess_wins(self):
		"""Regression guard for issue #22: surrounding whitespace is stripped before the
		length check, so a padded exact guess wins rather than costing a guess."""
		output = playGame([" dice "] * 5)
		self.assertIn("You got the word! It was DICE", output)
		self.assertNotIn("That isn't four characters long!", output)

	def test_inner_space_is_kept_and_scored(self):
		"""Only surrounding whitespace is stripped: the space in 'D CE' stays, so the guess is
		four characters long and is scored against 'DICE' with the space as a miss, giving
		three matches rather than being rejected or collapsed to 'DCE'."""
		output = playGame(["D CE"] * 5)
		self.assertNotIn("That isn't four characters long!", output)
		self.assertIn("That had 3 characters in common.", output)
		self.assertNotIn("You got the word!", output)

	def test_length_is_checked_before_case_mapping(self):
		"""Regression guard for issue #37: 'ß' upper-cases to 'SS', so the length is checked
		on the guess as typed. The three-character 'ßce' costs a guess as the wrong length
		instead of being scored as 'SSCE'."""
		output = playGame(["ßce", "DICE"])
		self.assertIn("That isn't four characters long!", output)
		self.assertIn("You have 4 guesses.", output)
		self.assertNotIn("in common", output)

	def test_case_mapping_keeps_characters_in_position(self):
		"""Regression guard for issue #37: the four-character 'ßICE' is scored rather than
		rejected as 'SSICE', and its 'I', 'C' and 'E' stay in the positions they were typed
		in, so three matches are reported."""
		output = playGame(["ßICE"] * 5)
		self.assertNotIn("That isn't four characters long!", output)
		self.assertIn("That had 3 characters in common.", output)

	def test_decomposed_accent_is_one_character(self):
		"""Regression guard for issue #76: 'DÍCE' typed as 'I' plus a combining acute accent
		(NFD, as macOS input produces) is the same four-character guess as the precomposed
		'Í', so it is scored with 'Í' as a miss rather than costing a guess as five long."""
		decomposed = "DI\u0301CE"
		precomposed = "D\u00cdCE"
		for guess in (decomposed, precomposed):
			with self.subTest(guess=ascii(guess)):
				output = playGame([guess] * 5)
				self.assertNotIn("That isn't four characters long!", output)
				self.assertIn("That had 3 characters in common.", output)

	def test_combining_mark_without_precomposed_form_still_counts(self):
		"""'Q' plus a combining acute accent has no precomposed form, so 'DICQ' with an accent
		on the 'Q' stays five characters after normalization and costs a guess as the wrong
		length rather than being scored."""
		output = playGame(["DICQ\u0301", "DICE"])
		self.assertIn("That isn't four characters long!", output)
		self.assertIn("You have 4 guesses.", output)
		self.assertIn("You got the word! It was DICE", output)

	def test_five_misses_end_game_revealing_word(self):
		"""Five scored misses spend every guess: the word is revealed and a sixth input,
		the exact word, is never read (it would otherwise win)."""
		output = playGame(["FOUR", "LIKE", "DOOR", "WHAT", "COKE", "DICE"])
		self.assertIn("You have 1 guess.", output)
		self.assertIn("The word was DICE", output)
		self.assertNotIn("You got the word!", output)
		self.assertEqual(output.count("Make your guess."), 5)

	def test_wrong_length_guesses_alone_exhaust_game(self):
		"""Each wrong-length guess costs one guess, so five of them end the game with the
		word revealed before the sixth input, the exact word, is read."""
		output = playGame(["AB"] * 5 + ["DICE"])
		self.assertEqual(output.count("That isn't four characters long!"), 5)
		self.assertIn("The word was DICE", output)
		self.assertNotIn("You got the word!", output)

	def test_win_on_final_guess_is_a_win(self):
		"""The exact word on the fifth and last guess wins: the loop scores it before the
		guesses run out, so the word is not revealed as a loss."""
		output = playGame(["FOUR", "LIKE", "DOOR", "WHAT", "DICE"])
		self.assertIn("You have 1 guess.", output)
		self.assertIn("You got the word! It was DICE", output)
		self.assertNotIn("The word was DICE", output)

	def test_win_stops_prompting(self):
		"""A win on the second guess ends the game: no further prompt is shown and the
		losing message is not printed."""
		output = playGame(["FOUR", "DICE", "FOUR"])
		self.assertIn("You got the word! It was DICE", output)
		self.assertEqual(output.count("Make your guess."), 2)
		self.assertNotIn("The word was DICE", output)

	def test_empty_guess_costs_one_guess(self):
		"""Pressing Enter without a guess is a wrong-length guess: it costs one guess and
		the next prompt still accepts a winning guess."""
		output = playGame(["", "DICE"])
		self.assertIn("That isn't four characters long!", output)
		self.assertIn("You have 4 guesses.", output)
		self.assertIn("You got the word! It was DICE", output)

	def test_undecodable_guess_costs_one_guess(self):
		"""Regression guard for issue #53: where input() itself raises, as it still can on a
		stdin the script does not reconfigure, the line costs one guess and the next prompt
		still accepts a winning guess."""
		undecodable = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
		output = playGame([undecodable, "DICE"])
		self.assertIn("That isn't four characters long!", output)
		self.assertIn("You have 4 guesses.", output)
		self.assertIn("You got the word! It was DICE", output)

	def test_end_of_input_ends_game_cleanly(self):
		"""Regression guard for issue #9: running out of input after one guess ends the
		game with the closing message rather than raising EOFError."""
		output = playGame(["LIKE", EOFError()])
		self.assertIn("That had 2 characters in common.", output)
		self.assertIn("The word was DICE", output)

	def test_closed_stream_ends_game_cleanly(self):
		"""Regression guard for issue #59: a stream lost after one guess ends the game with
		the closing message rather than raising RuntimeError."""
		output = playGame(["LIKE", RuntimeError("input(): lost sys.stdin")])
		self.assertIn("That had 2 characters in common.", output)
		self.assertIn("The word was DICE", output)

	def test_interrupt_ends_game_cleanly(self):
		"""Regression guard for issue #21: pressing Ctrl-C at the prompt ends the game
		with the closing message rather than raising KeyboardInterrupt."""
		output = playGame(["LIKE", KeyboardInterrupt()])
		self.assertIn("That had 2 characters in common.", output)
		self.assertIn("The word was DICE", output)


class TestMilestones(unittest.TestCase):
	def milestones(self, guesses):
		with patch("guessMyWord.reached") as reached:
			playGame(guesses)
		return list(dict.fromkeys(call.args[0] for call in reached.call_args_list))

	def test_nothingBeforeAFourLetterGuess(self):
		self.assertEqual(self.milestones(["a", EOFError()]), [])

	def test_firstGuess(self):
		self.assertEqual(self.milestones(["ZZZZ", EOFError()]), ["first-guess"])

	def test_findingTheWord(self):
		self.assertEqual(self.milestones(["DICE"]), ["first-guess", "word-found", "game-finished"])

	def test_usingUpTheGuesses(self):
		self.assertEqual(self.milestones(["ZZZZ"] * 5), ["first-guess", "game-finished"])

	def test_reachedTellsThePageAndNeverRaises(self):
		js = unittest.mock.Mock()
		with patch.dict(sys.modules, {"js": js}):
			guessMyWord.reached("word-found")
			js.takArcade.assert_called_once_with('{"kind": "reached", "milestone": "word-found"}')
			js.takArcade.side_effect = RuntimeError("no page")
			guessMyWord.reached("word-found")
		guessMyWord.reached("word-found")


if __name__ == "__main__":
	unittest.main()
