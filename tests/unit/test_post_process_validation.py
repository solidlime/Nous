"""Gap documentation tests: response validation gaps in the chat pipeline.

These tests document that response validation was historically absent from
PostProcessStep. After adding ResponseValidator (response_validator.py) and
integrating it into PostProcessStep.run(), some tests now verify detection
rather than absence.
"""
