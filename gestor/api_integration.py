import hmac
import json
import os
from datetime import datetime
from functools import wraps

from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from dashboard.models import ProxyPort, RoomSchedule, SystemSetting
from squid.squid_sync import apply_squid_changes
from .scheduler_service import process_room_schedules


VALID_MODES = ('ALLOWED', 'BLACKLIST', 'WHITELIST', 'BLOCKED')
MODE_LABELS = {
    'ALLOWED': 'Livre',
    'BLACKLIST': 'Navegação Segura',
    'WHITELIST': 'Navegação Restrita',
    'BLOCKED': 'Bloqueado',
}


def _get_expected_integration_token():
    """Retorna o token de integração configurado via env ou SystemSetting."""
    env_token = os.environ.get('SQUIDPANEL_INTEGRATION_TOKEN', '').strip()
    if env_token:
        return env_token
    return str(SystemSetting.get_value('integration_api_token', '') or '').strip()


def require_integration_token(view_func):
    """Autentica chamadas de integração externa via header X-Integration-Token."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        expected = _get_expected_integration_token()
        if not expected:
            return JsonResponse(
                {'success': False, 'error': 'Token de integração não configurado no SquidPanel.'},
                status=503,
            )

        provided = request.headers.get('X-Integration-Token', '').strip()
        if not provided or not hmac.compare_digest(provided, expected):
            return JsonResponse(
                {'success': False, 'error': 'Não autorizado.'},
                status=401,
            )
        return view_func(request, *args, **kwargs)

    return _wrapped


def _parse_json_body(request):
    if not request.body:
        return {}
    try:
        data = json.loads(request.body.decode('utf-8'))
        return data if isinstance(data, dict) else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def _serialize_port(port):
    active_sched = None
    if port.active_schedule_id and port.active_schedule:
        active_sched = {
            'id': port.active_schedule.id,
            'name': port.active_schedule.name,
            'end_time': port.active_schedule.end_time.strftime('%H:%M'),
        }

    return {
        'id': port.id,
        'name': port.name,
        'slug': port.slug,
        'port_number': port.port_number,
        'group_id': port.group_id,
        'group_name': port.group.name if port.group else '',
        'current_status': port.current_status,
        'status_label': MODE_LABELS.get(port.current_status, port.get_current_status_display()),
        'last_status_source': port.last_status_source,
        'status_source_info': port.status_source_info,
        'active_schedule': active_sched,
        'updated_at': timezone.localtime(port.updated_at).isoformat() if port.updated_at else None,
    }


def _serialize_schedule(schedule, now=None):
    if now is None:
        now = timezone.localtime(timezone.now())

    days_list = [d for d in (schedule.days_of_week or '').split(',') if d != '']
    day_map = {'0': 'Seg', '1': 'Ter', '2': 'Qua', '3': 'Qui', '4': 'Sex', '5': 'Sáb', '6': 'Dom'}
    return {
        'id': schedule.id,
        'port_id': schedule.port_id,
        'port_name': schedule.port.name if schedule.port else '',
        'port_number': schedule.port.port_number if schedule.port else None,
        'name': schedule.name,
        'schedule_type': schedule.schedule_type,
        'specific_date': schedule.specific_date.strftime('%Y-%m-%d') if schedule.specific_date else '',
        'days_of_week': days_list,
        'days_of_week_display': [day_map[d] for d in days_list if d in day_map],
        'days_display': schedule.days_display,
        'start_time': schedule.start_time.strftime('%H:%M'),
        'end_time': schedule.end_time.strftime('%H:%M'),
        'action': schedule.action,
        'action_label': MODE_LABELS.get(schedule.action, schedule.action),
        'revert_action': schedule.revert_action,
        'revert_action_label': MODE_LABELS.get(schedule.revert_action, schedule.revert_action),
        'is_enabled': schedule.is_enabled,
        'current_state': schedule.current_state,
        'is_active_now': schedule.is_in_effect_now(now),
        'last_run_at': timezone.localtime(schedule.last_run_at).isoformat() if schedule.last_run_at else None,
    }


def _validate_schedule_payload(data):
    """Valida e normaliza payload de criação/edição de RoomSchedule."""
    name = str(data.get('name', '')).strip()
    port_id = data.get('port_id')
    schedule_type = str(data.get('schedule_type', 'RECURRENT')).strip().upper()
    specific_date_str = str(data.get('specific_date', '') or '').strip()
    raw_days = data.get('days_of_week', [])
    start_time_str = str(data.get('start_time', '')).strip()
    end_time_str = str(data.get('end_time', '')).strip()
    action = str(data.get('action', 'ALLOWED')).strip().upper()
    revert_action = str(data.get('revert_action', 'BLOCKED')).strip().upper()
    is_enabled = bool(data.get('is_enabled', True))

    if not name or not port_id or not start_time_str or not end_time_str:
        return None, 'Preencha todos os campos obrigatórios para o agendamento.'

    if schedule_type not in ('RECURRENT', 'ONETIME'):
        return None, 'Tipo de agendamento inválido.'

    if action not in VALID_MODES or revert_action not in VALID_MODES:
        return None, 'Ação ou ação de reversão inválida.'

    try:
        port = ProxyPort.objects.select_related('group').get(id=int(port_id), is_active=True)
    except (ValueError, TypeError, ProxyPort.DoesNotExist):
        return None, 'Sala não encontrada ou inativa.'

    try:
        start_time = datetime.strptime(start_time_str, '%H:%M').time()
        end_time = datetime.strptime(end_time_str, '%H:%M').time()
    except ValueError:
        return None, 'Formato de horário inválido (utilize HH:MM).'

    specific_date = None
    days_str = ''
    if schedule_type == 'ONETIME':
        if not specific_date_str:
            return None, 'Informe a data específica para o agendamento pontual.'
        try:
            specific_date = datetime.strptime(specific_date_str, '%Y-%m-%d').date()
        except ValueError:
            return None, 'Formato de data inválido (utilize YYYY-MM-DD).'
    else:
        if isinstance(raw_days, str):
            days_list = [d.strip() for d in raw_days.split(',') if d.strip() != '']
        elif isinstance(raw_days, list):
            days_list = [str(d).strip() for d in raw_days if str(d).strip() != '']
        else:
            days_list = []

        valid_days = {'0', '1', '2', '3', '4', '5', '6'}
        if not days_list or any(d not in valid_days for d in days_list):
            return None, 'Selecione ao menos um dia da semana válido para o agendamento recorrente.'
        days_str = ','.join(sorted(set(days_list)))

    return {
        'port': port,
        'name': name,
        'schedule_type': schedule_type,
        'specific_date': specific_date,
        'days_of_week': days_str,
        'start_time': start_time,
        'end_time': end_time,
        'action': action,
        'revert_action': revert_action,
        'is_enabled': is_enabled,
    }, None


@csrf_exempt
@require_GET
@require_integration_token
def integration_rooms_list_api(request):
    """Lista todas as salas/portas ativas e seu status atual."""
    ports = ProxyPort.objects.select_related('group', 'active_schedule', 'last_modified_by').filter(
        is_active=True
    ).order_by('group__name', 'port_number')
    return JsonResponse({
        'success': True,
        'rooms': [_serialize_port(p) for p in ports],
    })


@csrf_exempt
@require_POST
@require_integration_token
def integration_room_set_mode_api(request, port_id):
    """Altera o modo imediato de uma sala e aplica no Squid."""
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({'success': False, 'error': 'JSON inválido.'}, status=400)

    port = get_object_or_404(ProxyPort.objects.select_related('group'), id=port_id, is_active=True)
    new_mode = str(data.get('mode', '')).strip().upper()
    if new_mode not in VALID_MODES:
        return JsonResponse(
            {'success': False, 'error': f'Modo inválido. Opções válidas: {", ".join(VALID_MODES)}'},
            status=400,
        )

    port.current_status = new_mode
    port.last_status_source = 'MANUAL'
    port.last_modified_by = None
    port.active_schedule = None
    port.save()

    ok, squid_msg = apply_squid_changes()

    return JsonResponse({
        'success': True,
        'room': _serialize_port(port),
        'squid_synced': ok,
        'squid_message': squid_msg,
        'message': f"Modo da sala '{port.name}' alterado para {MODE_LABELS[new_mode]}!",
    })


@csrf_exempt
@require_GET
@require_integration_token
def integration_schedules_list_api(request):
    """Lista agendamentos das salas ativas."""
    schedules = RoomSchedule.objects.select_related('port').filter(
        port__is_active=True
    ).order_by('-is_enabled', 'start_time', 'name')

    port_id = request.GET.get('port_id', '').strip()
    if port_id.isdigit():
        schedules = schedules.filter(port_id=int(port_id))

    now = timezone.localtime(timezone.now())
    return JsonResponse({
        'success': True,
        'schedules': [_serialize_schedule(s, now=now) for s in schedules],
    })


@csrf_exempt
@require_POST
@require_integration_token
def integration_schedule_create_api(request):
    """Cria um agendamento de sala e executa o scheduler."""
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({'success': False, 'error': 'JSON inválido.'}, status=400)

    cleaned, error = _validate_schedule_payload(data)
    if error:
        return JsonResponse({'success': False, 'error': error}, status=400)

    schedule = RoomSchedule.objects.create(**cleaned)
    scheduler_result = process_room_schedules()
    schedule.refresh_from_db()

    return JsonResponse({
        'success': True,
        'schedule': _serialize_schedule(schedule),
        'scheduler': scheduler_result,
        'message': f"Agendamento '{schedule.name}' criado com sucesso!",
    }, status=201)


@csrf_exempt
@require_POST
@require_integration_token
def integration_schedule_edit_api(request, schedule_id):
    """Edita um agendamento existente e sincroniza o scheduler."""
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({'success': False, 'error': 'JSON inválido.'}, status=400)

    schedule = get_object_or_404(RoomSchedule.objects.select_related('port'), id=schedule_id)
    cleaned, error = _validate_schedule_payload(data)
    if error:
        return JsonResponse({'success': False, 'error': error}, status=400)

    was_active = schedule.current_state == 'ACTIVE'
    for field, value in cleaned.items():
        setattr(schedule, field, value)

    if was_active and not schedule.is_enabled:
        schedule.port.current_status = schedule.revert_action
        schedule.port.last_status_source = 'SCHEDULE'
        schedule.port.active_schedule = None
        schedule.port.save()
        schedule.current_state = 'INACTIVE'
        apply_squid_changes()

    schedule.save()
    scheduler_result = process_room_schedules()
    schedule.refresh_from_db()

    return JsonResponse({
        'success': True,
        'schedule': _serialize_schedule(schedule),
        'scheduler': scheduler_result,
        'message': f"Agendamento '{schedule.name}' atualizado com sucesso!",
    })


@csrf_exempt
@require_POST
@require_integration_token
def integration_schedule_toggle_api(request, schedule_id):
    """Ativa ou pausa um agendamento e atualiza a sala se necessário."""
    schedule = get_object_or_404(RoomSchedule.objects.select_related('port'), id=schedule_id)
    was_active = schedule.current_state == 'ACTIVE'
    schedule.is_enabled = not schedule.is_enabled

    if was_active and not schedule.is_enabled:
        schedule.port.current_status = schedule.revert_action
        schedule.port.last_status_source = 'SCHEDULE'
        schedule.port.active_schedule = None
        schedule.port.save()
        schedule.current_state = 'INACTIVE'
        apply_squid_changes()

    schedule.save()
    scheduler_result = process_room_schedules()
    schedule.refresh_from_db()

    status_label = 'habilitado' if schedule.is_enabled else 'pausado'
    return JsonResponse({
        'success': True,
        'schedule': _serialize_schedule(schedule),
        'scheduler': scheduler_result,
        'message': f"Agendamento '{schedule.name}' {status_label} com sucesso!",
    })


@csrf_exempt
@require_POST
@require_integration_token
def integration_schedule_delete_api(request, schedule_id):
    """Exclui um agendamento, revertendo a sala caso estivesse ativo."""
    schedule = get_object_or_404(RoomSchedule.objects.select_related('port'), id=schedule_id)
    name = schedule.name
    was_active = schedule.current_state == 'ACTIVE'
    port = schedule.port
    revert_action = schedule.revert_action

    schedule.delete()

    if was_active:
        port.current_status = revert_action
        port.last_status_source = 'SCHEDULE'
        port.active_schedule = None
        port.save()
        apply_squid_changes()

    scheduler_result = process_room_schedules()
    return JsonResponse({
        'success': True,
        'scheduler': scheduler_result,
        'message': f"Agendamento '{name}' excluído com sucesso!",
    })


@csrf_exempt
@require_POST
@require_integration_token
def integration_schedule_run_check_api(request):
    """Executa manualmente a checagem de agendamentos."""
    result = process_room_schedules()
    return JsonResponse(result)
