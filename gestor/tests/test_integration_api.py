import json
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from dashboard.models import ProxyGroup, ProxyPort, RoomSchedule, SystemSetting


class IntegrationAPITests(TestCase):
    def setUp(self):
        self.token = 'test-integration-token-123'
        SystemSetting.objects.update_or_create(
            key='integration_api_token',
            defaults={'value': self.token},
        )
        self.group = ProxyGroup.objects.create(name='Escolas', slug='escolas', is_active=True)
        self.port = ProxyPort.objects.create(
            group=self.group,
            port_number=9020,
            name='Sala 1',
            slug='sala-1',
            current_status='BLOCKED',
            is_active=True,
        )
        self.headers = {'HTTP_X_INTEGRATION_TOKEN': self.token}

    def test_requires_valid_token(self):
        resp = self.client.get(reverse('integration_rooms_list'))
        self.assertEqual(resp.status_code, 401)

        resp_invalid = self.client.get(
            reverse('integration_rooms_list'),
            HTTP_X_INTEGRATION_TOKEN='wrong',
        )
        self.assertEqual(resp_invalid.status_code, 401)

    def test_list_rooms(self):
        resp = self.client.get(reverse('integration_rooms_list'), **self.headers)
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertTrue(payload['success'])
        self.assertEqual(len(payload['rooms']), 1)
        self.assertEqual(payload['rooms'][0]['name'], 'Sala 1')
        self.assertEqual(payload['rooms'][0]['current_status'], 'BLOCKED')

    @patch('gestor.api_integration.apply_squid_changes', return_value=(True, 'OK'))
    def test_set_room_mode(self, mock_apply):
        resp = self.client.post(
            reverse('integration_room_set_mode', args=[self.port.id]),
            data=json.dumps({'mode': 'ALLOWED'}),
            content_type='application/json',
            **self.headers,
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertTrue(payload['success'])
        self.assertEqual(payload['room']['current_status'], 'ALLOWED')
        self.port.refresh_from_db()
        self.assertEqual(self.port.current_status, 'ALLOWED')
        mock_apply.assert_called_once()

    @patch('gestor.api_integration.apply_squid_changes', return_value=(True, 'OK'))
    @patch('gestor.scheduler_service.apply_squid_changes', return_value=(True, 'OK'))
    def test_schedule_crud_lifecycle(self, _mock_sched_apply, _mock_api_apply):
        # Create
        create_resp = self.client.post(
            reverse('integration_schedule_create'),
            data=json.dumps({
                'port_id': self.port.id,
                'name': 'Aula Manha',
                'schedule_type': 'RECURRENT',
                'days_of_week': ['0', '2', '4'],
                'start_time': '08:00',
                'end_time': '11:30',
                'action': 'BLACKLIST',
                'revert_action': 'BLOCKED',
                'is_enabled': True,
            }),
            content_type='application/json',
            **self.headers,
        )
        self.assertEqual(create_resp.status_code, 201)
        schedule_id = create_resp.json()['schedule']['id']

        # List
        list_resp = self.client.get(reverse('integration_schedules_list'), **self.headers)
        self.assertEqual(list_resp.status_code, 200)
        self.assertEqual(len(list_resp.json()['schedules']), 1)

        # Edit
        edit_resp = self.client.post(
            reverse('integration_schedule_edit', args=[schedule_id]),
            data=json.dumps({
                'port_id': self.port.id,
                'name': 'Aula Tarde',
                'schedule_type': 'ONETIME',
                'specific_date': '2026-12-20',
                'start_time': '14:00',
                'end_time': '17:00',
                'action': 'ALLOWED',
                'revert_action': 'BLOCKED',
                'is_enabled': True,
            }),
            content_type='application/json',
            **self.headers,
        )
        self.assertEqual(edit_resp.status_code, 200)
        self.assertEqual(edit_resp.json()['schedule']['name'], 'Aula Tarde')

        # Toggle
        toggle_resp = self.client.post(
            reverse('integration_schedule_toggle', args=[schedule_id]),
            **self.headers,
        )
        self.assertEqual(toggle_resp.status_code, 200)
        self.assertFalse(toggle_resp.json()['schedule']['is_enabled'])

        # Delete
        del_resp = self.client.post(
            reverse('integration_schedule_delete', args=[schedule_id]),
            **self.headers,
        )
        self.assertEqual(del_resp.status_code, 200)
        self.assertEqual(RoomSchedule.objects.count(), 0)
