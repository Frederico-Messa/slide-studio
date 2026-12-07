from __future__ import annotations

import unittest

from studio.languages import expand_language, language_versions, slide_titles, validate_source

HEADER = """---
title: "{{pt-BR}}Boas-vindas{{en}}Welcome{{/}}"
format:
  revealjs:
    theme: simple
execute:
  enabled: false
---

"""


class LanguageMarkupTests(unittest.TestCase):
    def test_groups_keep_the_matching_language_and_shared_text(self) -> None:
        text = 'Rio Grande do Sul · {{pt-BR}}Brasil{{en}}Brazil{{/}}\n<img alt="{{en}}Laboratory{{pt-BR}}Laboratório{{/}}" src="lab.png">'
        self.assertEqual(language_versions(text), {
            'pt-BR': 'Rio Grande do Sul · Brasil\n<img alt="Laboratório" src="lab.png">',
            'en': 'Rio Grande do Sul · Brazil\n<img alt="Laboratory" src="lab.png">',
        })

    def test_groups_span_lines_and_may_leave_one_language_empty(self) -> None:
        text = '- One\n{{pt-BR}}- Dois\n- Três\n{{en}}{{/}}- Four\n'
        self.assertEqual(expand_language(text, 'pt-BR'), '- One\n- Dois\n- Três\n- Four\n')
        self.assertEqual(expand_language(text, 'en'), '- One\n- Four\n')

    def test_references_inside_groups_are_kept_verbatim(self) -> None:
        text = '{{pt-BR}}Mais de {{fact:Students.total}} alunos{{en}}More than {{fact:Students.total}} students{{/}}'
        self.assertEqual(expand_language(text, 'en'), 'More than {{fact:Students.total}} students')

    def test_errors_name_the_line_and_problem(self) -> None:
        cases = {
            'a\nb{{/}}': 'Line 2: {{/}} closes no language group',
            'a\n{{pt-BR}}x{{/}}': 'Line 2: language group lacks {{en}}',
            'a\n{{pt-BR}}x{{en}}y\n{{pt-BR}}z{{/}}': 'Line 3: {{pt-BR}} repeats a language of the group opened on line 2; close that group with {{/}} first, since groups cannot be nested',
            'a\n\n{{en}}x{{pt-BR}}\ny': 'Line 3: language group is not closed with {{/}}',
        }
        for text, message in cases.items():
            with self.subTest(text=text), self.assertRaises(ValueError) as context:
                expand_language(text, 'pt-BR')
            self.assertEqual(str(context.exception), message)
        with self.assertRaisesRegex(ValueError, 'Invalid language'):
            expand_language('text', 'fr')

    def test_source_validation_keeps_groups_inside_one_slide(self) -> None:
        valid = HEADER + '## {{pt-BR}}Capa{{en}}Cover{{/}} {#cover}\n\nText\n\n## Fim {#end}\n'
        self.assertEqual(validate_source(valid), ['cover', 'end'])
        self.assertEqual(slide_titles(valid), {'cover': {'pt-BR': 'Capa', 'en': 'Cover'}, 'end': {'pt-BR': 'Fim', 'en': 'Fim'}})
        self.assertTrue(expand_language(valid, 'en').startswith('---\ntitle: "Welcome"\n'))
        spanning = HEADER + '## Capa {#cover}\n\n{{pt-BR}}Texto\n\n## Fim {#end}\n{{en}}Text{{/}}\n'
        with self.assertRaisesRegex(ValueError, r'^Slide cover: Line 12: language group is not closed'):
            validate_source(spanning)
        broken_header = HEADER.replace('{{/}}', '')
        with self.assertRaisesRegex(ValueError, r'^Line 2: language group is not closed'):
            validate_source(broken_header + '## Capa {#cover}\n')


if __name__ == '__main__':
    unittest.main()
