"""The uploaded values reach the model, the conditions and the output as written.

The source file used to be read with pandas' defaults, so 'N/A' and 'None'
came out blank, '007' came out as 7, and an empty cell was the word 'nan' in
the prompt and "not empty" to a condition.

The model client is mocked; nothing here touches the network.
"""
from unittest import mock

import pandas as pd
from django.urls import reverse

from . import utils
from .test_failures import FailureTestBase, _FakeClient, _ok_answer

# 'code' and 'qty' are numeric-looking all the way down, which is what makes
# pandas convert them; 'qty' has a gap, which turns an int column into floats.
SOURCE = {
    'name': ['Ada', 'Grace', 'Alan', 'Edsger'],
    'code': ['007', '010', '', '042'],
    'qty':  ['1', '', '1.50', '3'],
    'note': ['N/A', 'None', '', 'null'],
}


class SourceValueTests(FailureTestBase):

    def run_on_source(self, definition):
        csv_path = self._media_path('source.csv')
        pd.DataFrame(SOURCE).to_csv(csv_path, index=False)
        config_path, defs = self.write_config_csv([definition])
        fake = _FakeClient(_ok_answer())
        with mock.patch.object(utils, 'get_llm_client', return_value=(fake, 'test-model')):
            self.run_tagger(csv_path, config_path, defs, input_columns=list(SOURCE))
        out = pd.read_csv(self.tagged_path_for(csv_path), dtype=str, keep_default_na=False)
        return out, fake

    def test_source_columns_are_written_back_unchanged(self):
        out, _ = self.run_on_source({'OutputColumn': 'ok', 'PromptTemplate': 'check'})

        for column, values in SOURCE.items():
            self.assertEqual(out[column].tolist(), values, column)

    def test_the_prompt_shows_each_value_as_written(self):
        _, fake = self.run_on_source({'OutputColumn': 'ok', 'PromptTemplate': 'check {code}'})

        for i, prompt in enumerate(fake.prompts):
            for column, values in SOURCE.items():
                self.assertIn(f'\n  {column}: {values[i]}\n', prompt)
            self.assertIn(f'Task: check {SOURCE["code"][i]}\n', prompt)
            self.assertNotIn('nan', prompt)

    def test_an_empty_cell_is_empty_to_a_condition(self):
        out, fake = self.run_on_source({
            'OutputColumn': 'ok', 'PromptTemplate': 'check', 'ConditionField': 'note',
            'ConditionOp': 'is_not_empty', 'ConditionValue': '', 'DefaultValue': 'skip'})

        self.assertEqual(out['ok'].tolist(), ['YES', 'YES', 'skip', 'YES'])
        self.assertEqual(len(fake.prompts), 3)

    def test_na_text_is_a_value_to_a_condition(self):
        out, _ = self.run_on_source({
            'OutputColumn': 'ok', 'PromptTemplate': 'check', 'ConditionField': 'note',
            'ConditionOp': '==', 'ConditionValue': 'N/A', 'DefaultValue': 'skip'})

        self.assertEqual(out['ok'].tolist(), ['YES', 'skip', 'skip', 'skip'])

    def test_none_as_the_default_value_is_written(self):
        out, _ = self.run_on_source({
            'OutputColumn': 'ok', 'PromptTemplate': 'check', 'ConditionField': 'name',
            'ConditionOp': '==', 'ConditionValue': 'Ada', 'DefaultValue': 'None'})

        self.assertEqual(out['ok'].tolist(), ['YES', 'None', 'None', 'None'])

    def test_picking_another_image_leaves_the_other_cells_alone(self):
        tagged = self._media_path('source_tagged.csv')
        pd.DataFrame({'code': ['007', '010'], 'pic': ['a.png', 'b.png']}).to_csv(tagged, index=False)

        utils.select_image_candidate(tagged, 0, 'pic', 'c.png')

        out = pd.read_csv(tagged, dtype=str)
        self.assertEqual(out['code'].tolist(), ['007', '010'])
        self.assertEqual(out['pic'].tolist(), ['c.png', 'b.png'])

    def test_an_image_test_run_copies_the_rows_as_written(self):
        csv_path = self._media_path('source.csv')
        pd.DataFrame(SOURCE).to_csv(csv_path, index=False)

        _, copy_path, _ = utils.create_image_test_run_project(
            csv_path, '', 'source', sample_size=len(SOURCE['name']))

        out = pd.read_csv(copy_path, dtype=str, keep_default_na=False)
        for column, values in SOURCE.items():
            self.assertEqual(sorted(out[column]), sorted(values), column)

    def test_the_results_table_shows_leading_zeros(self):
        csv_path = self._media_path('source.csv')
        codes = ['007', '010', '011', '042']   # no gap: pandas would read ints
        data = pd.DataFrame(SOURCE).assign(code=codes, ok='YES', ok_exp='')
        data.to_csv(csv_path, index=False)
        data.to_csv(self.tagged_path_for(csv_path), index=False)
        session = self.client.session
        session['csv_filepath'] = csv_path
        session.save()

        response = self.client.get(reverse('results'))

        shown = [cell['value'] for row in response.context['table_rows']
                 for cell in row if cell['column'] == 'code']
        self.assertEqual(shown, codes)
