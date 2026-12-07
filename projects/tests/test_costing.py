"""Safety net for the money-critical parts of the tracker.
Run with:  python manage.py test projects
(Takes a few seconds, uses a throw-away database, never touches live data.)"""
import json
from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from projects.models import (
    CustomerProfile, Product, Project, ProjectCost, ProjectCostLine, ProjectDocument, Reminder,
)
from projects.views.costing import inhang_cost
from projects.views.utils import cost_buying_parts, inboard_rail_code


@override_settings(SECURE_SSL_REDIRECT=False)
class Base(TestCase):
    def setUp(self):
        from projects.views.utils import clear_price_cache
        clear_price_cache()   # the price cache must not leak between tests
        self.user = User.objects.create_user('tester', password='x')
        self.other = User.objects.create_user('other', password='x')
        self.client.force_login(self.user)
        self.project = Project.objects.create(customer='Test Co')
        self.cost = ProjectCost.objects.filter(project=self.project).first() or \
            ProjectCost.objects.create(project=self.project, label='Option A', order=0)

    def post_json(self, url, data, client=None):
        return (client or self.client).post(url, json.dumps(data), content_type='application/json')

    def line(self, **kw):
        d = dict(cost=self.cost, line_type='stock', description='Item', quantity=1, unit_cost=0)
        d.update(kw)
        return ProjectCostLine.objects.create(**d)


class BuyingTotalTests(Base):
    def test_total_is_sum_of_line_totals(self):
        self.line(quantity=10, unit_cost='2.50')
        self.line(quantity=3, unit_cost='4.00')
        parts = cost_buying_parts(self.cost)
        self.assertEqual(parts['lines_total'], 37.0)
        self.assertEqual(parts['buying_total'], 37.0)

    def test_frames_count_two_uprights_each(self):
        self.line(line_type='frame', quantity=5, unit_cost='20')
        self.assertEqual(cost_buying_parts(self.cost)['total_uprights'], 10)

    def test_empty_costing_is_zero(self):
        self.assertEqual(cost_buying_parts(self.cost)['buying_total'], 0)


class HangingRailTests(Base):
    def test_depth_15_always_uses_plain_hrs15(self):
        self.assertEqual(inboard_rail_code('15'), 'HRS15')
        Product.objects.create(code='HRS15/3N', description='x', cost_price=1)
        self.assertEqual(inboard_rail_code('15'), 'HRS15')

    def test_other_depths_keep_3n_default(self):
        for d in ('21', '24', '27'):
            self.assertEqual(inboard_rail_code(d), f'HRS{d}/3N')

    def test_inhang_cost_uses_stock_prices(self):
        Product.objects.create(code='HRS15', description='rail', cost_price='2.00')
        Product.objects.create(code='25MMFLOCOATTUBE1MM', description='tube', cost_price='3.00')
        price, missing = inhang_cost(1000, 15)
        self.assertEqual(price, 7.0)          # 2 rails + 1 tube
        self.assertEqual(missing, [])

    def test_inhang_cost_uses_two_tubes_for_deep_bays(self):
        Product.objects.create(code='HRS30/3N', description='rail', cost_price='2.00')
        Product.objects.create(code='25MMFLOCOATTUBE1MM', description='tube', cost_price='3.00')
        price, _ = inhang_cost(1000, 30)
        self.assertEqual(price, 10.0)         # 2 rails + 2 tubes

    def test_missing_price_is_reported_not_hidden(self):
        price, missing = inhang_cost(1000, 15)
        self.assertEqual(price, 0.0)
        self.assertIn('HRS15', missing)


class ShelfToggleTests(Base):
    """The Melamine / No Deck tick boxes must only change the shelf's price and wording."""
    def setUp(self):
        super().setUp()
        self.shelf = self.line(line_type='shelf', description='TFCV Shelf 48" x 18" (Chipboard)',
                               size='TFCV x 48 x 18', quantity=80, unit_cost='8.88')

    def test_melamine_changes_price_not_quantity(self):
        r = self.post_json(f'/cost-line/{self.shelf.pk}/update/', {'melamine': True}).json()
        self.assertTrue(r['ok'])
        self.shelf.refresh_from_db()
        self.assertEqual(float(self.shelf.quantity), 80)
        self.assertTrue(self.shelf.melamine)
        self.assertIn('(Melamine)', self.shelf.description)

    def test_no_deck_switches_melamine_off(self):
        self.post_json(f'/cost-line/{self.shelf.pk}/update/', {'melamine': True})
        r = self.post_json(f'/cost-line/{self.shelf.pk}/update/', {'no_deck': True}).json()
        self.assertTrue(r['no_deck'])
        self.assertFalse(r['melamine'])

    def test_costing_page_cells_line_up_with_the_scripts(self):
        """Guards against the Dec 2026 bug: the tick-box script used fixed column numbers, so
        adding a column to the table broke it. Melamine must be cell 4, No Deck cell 5."""
        html = self.client.get(f'/project/{self.project.pk}/cost/').content.decode()
        self.assertIn('td:nth-child(4) input', html)     # Melamine
        self.assertIn('td:nth-child(5) input', html)     # No Deck
        # the page shows a working copy of the option, so find the shelf row by its content
        row = next(r.split('</tr>')[0] for r in html.split('<tr id="cl-')[1:] if 'toggleMelamine' in r)
        cells = row.split('<td')[1:]
        self.assertIn('toggleMelamine', cells[3])
        self.assertIn('toggleNoDeck', cells[4])


class PrintOptionTests(Base):
    def setUp(self):
        super().setUp()
        self.cost.label, self.cost.is_accepted = 'Option A', True
        self.cost.save()
        self.line(description='Only in A', quantity=1, unit_cost=1)
        self.opt_b = ProjectCost.objects.create(project=self.project, label='Option B', order=1)
        ProjectCostLine.objects.create(cost=self.opt_b, line_type='stock', description='Only in B',
                                       quantity=1, unit_cost=2)

    def test_print_defaults_to_approved_option(self):
        html = self.client.get(f'/project/{self.project.pk}/cost/print/').content.decode()
        self.assertIn('Only in A', html)
        self.assertNotIn('Only in B', html)

    def test_print_shows_the_option_you_are_viewing(self):
        html = self.client.get(f'/project/{self.project.pk}/cost/print/?option={self.opt_b.pk}').content.decode()
        self.assertIn('Only in B', html)
        self.assertNotIn('Only in A', html)
        self.assertIn('Option B', html)

    def test_option_from_another_project_is_ignored(self):
        other = Project.objects.create(customer='Elsewhere')
        oc = ProjectCost.objects.create(project=other, label='Secret', order=0)
        ProjectCostLine.objects.create(cost=oc, line_type='stock', description='Other project line',
                                       quantity=1, unit_cost=9)
        html = self.client.get(f'/project/{self.project.pk}/cost/print/?option={oc.pk}').content.decode()
        self.assertNotIn('Other project line', html)


class CustomerNotesTests(Base):
    def test_notes_banner_shows_on_costing_page(self):
        cp = CustomerProfile.objects.create(name='Test Co', important_notes='Deliver before 8am')
        self.project.customer_profile = cp
        self.project.save()
        html = self.client.get(f'/project/{self.project.pk}/cost/').content.decode()
        self.assertIn('Deliver before 8am', html)

    def test_no_banner_without_notes(self):
        html = self.client.get(f'/project/{self.project.pk}/cost/').content.decode()
        self.assertNotIn('Important notes for', html)


class CalendarEventTests(Base):
    def make(self, **kw):
        d = dict(title='Site visit', date=date.today().isoformat(), all_day=True, visibility='private')
        d.update(kw)
        return self.post_json('/calendar/event/save/', d)

    def test_private_event_hidden_from_other_users(self):
        self.make(title='Secret meeting')
        other = self.client_class(); other.force_login(self.other)
        self.assertNotIn('Secret meeting', other.get('/calendar/').content.decode())
        self.assertIn('Secret meeting', self.client.get('/calendar/').content.decode())

    def test_shared_event_visible_but_only_creator_can_change(self):
        ev_id = self.make(title='Team zoom', visibility='everyone').json()['id']
        other = self.client_class(); other.force_login(self.other)
        self.assertIn('Team zoom', other.get('/calendar/').content.decode())
        r = self.post_json(f'/calendar/event/{ev_id}/save/', {'title': 'x', 'date': date.today().isoformat(),
                                                             'all_day': True}, client=other)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(other.post(f'/calendar/event/{ev_id}/delete/').status_code, 403)

    def test_validation(self):
        self.assertEqual(self.make(title='').status_code, 400)
        self.assertEqual(self.make(all_day=False, start_time='').status_code, 400)
        self.assertEqual(self.make(all_day=False, start_time='11:00', end_time='10:00').status_code, 400)

    def test_reminder_goes_only_to_creator_and_is_removed_with_event(self):
        day = (date.today() + timedelta(days=5)).isoformat()
        ev_id = self.make(date=day, all_day=False, start_time='10:00', visibility='everyone',
                          remind='60').json()['id']
        rem = Reminder.objects.get(event_id=ev_id)
        self.assertEqual(rem.notify_user, self.user)
        self.assertEqual(Reminder.objects.filter(event_id=ev_id).count(), 1)
        self.client.post(f'/calendar/event/{ev_id}/delete/')
        self.assertEqual(Reminder.objects.filter(event_id=ev_id).count(), 0)

    def test_reminder_in_the_past_is_refused_on_create(self):
        r = self.make(date=date.today().isoformat(), all_day=False, start_time='00:01', remind='15')
        self.assertEqual(r.status_code, 400)


class DocumentTypeTests(Base):
    def test_supplier_quote_is_a_document_type(self):
        self.assertIn('supplier_quote', dict(ProjectDocument.DOC_TYPES))

    def test_upload_page_offers_split_safety_types(self):
        html = self.client.get(f'/project/{self.project.pk}/files/').content.decode()
        for needle in ("supplier_quote", "risk_assessment", "method_statement"):
            self.assertIn(needle, html)


class WeightTests(Base):
    """Est. Weight: Stock weights first, then the built-in table; gaps are reported."""
    def setUp(self):
        super().setUp()
        self.line(line_type='frame', size='frame x 84 x 15 x BTP', quantity=6, unit_cost=10, description='Frame')
        self.shelf = self.line(line_type='shelf', size='tfcv x 36 x 15', quantity=10, unit_cost=5,
                               description='TFCV Shelf 36" x 15" (Chipboard)')
        self.line(line_type='inhang', description='Inboard Hanging 48" x 15"', quantity=2, unit_cost=5)

    def weight(self):
        from projects.views.costing import estimate_cost_weight, generate_picking_reference
        lines = list(self.cost.lines.all())
        return estimate_cost_weight(lines, generate_picking_reference(lines))

    def test_fallback_table_used_when_stock_has_no_weight(self):
        w = self.weight()
        # 12 posts x 3.2 + 18 connectors x 0.5 + 10 TFCV36 x 1.5 = 62.4 (boards/rails have no weight yet)
        self.assertEqual(w['total'], 62.4)
        self.assertIn('HRS15', w['missing'])
        self.assertIn('36X15', w['missing'])

    def test_stock_weight_beats_the_table_and_fills_gaps(self):
        Product.objects.create(code='BTP84', description='Post', cost_price=1, weight='10')
        Product.objects.create(code='36X15', description='Board', cost_price=1, weight='3.65')
        Product.objects.create(code='HRS15', description='Rail', cost_price=1, weight='0.4')
        w = self.weight()
        # 12x10 + 18x0.5 + 10x1.5 + 10x3.65 + 4x0.4 = 120 + 9 + 15 + 36.5 + 1.6
        self.assertEqual(w['total'], 182.1)
        self.assertNotIn('HRS15', w['missing'])
        self.assertNotIn('36X15', w['missing'])

    def test_no_deck_removes_the_board_weight(self):
        Product.objects.create(code='36X15', description='Board', cost_price=1, weight='3.65')
        before = self.weight()['total']
        ProjectCostLine.objects.filter(pk=self.shelf.pk).update(no_deck=True)
        after = self.weight()['total']
        self.assertEqual(round(before - after, 1), 36.5)

    def test_longspan_parts_are_weighed(self):
        from projects.longspan_data import ls_explode_frame
        self.line(line_type='ls_frame', size='lsframe x 2500 x 600 x galv', quantity=4, unit_cost=20, description='LS')
        codes = list(ls_explode_frame(2500, 600, 4, 'galv'))
        for c in codes:
            Product.objects.get_or_create(code=c, defaults=dict(description=c, cost_price=1, weight='2'))
        base = self.weight()['total']
        self.assertGreater(base, 62.4)

    def test_costing_page_shows_weight_and_missing_warning(self):
        html = self.client.get(f'/project/{self.project.pk}/cost/').content.decode()
        self.assertIn('id="est-weight"', html)
        self.assertIn('No weight in Stock for', html)

    def test_stock_reference_endpoint_returns_weight_for_live_refresh(self):
        r = self.client.get(f'/cost/{self.cost.pk}/stock-reference/').json()
        self.assertEqual(r['weight'], 62.4)
        self.assertIn('HRS15', r['weight_missing'])
