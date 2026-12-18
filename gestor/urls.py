from django.urls import path
from . import api_integration, views

urlpatterns = [
    # Dashboard Principal do Gestor
    path('', views.gestor_dashboard_view, name='gestor_dashboard'),

    # Endpoints AJAX de Controle e Sincronização em Tempo Real
    path('api/ports/<int:port_id>/set-mode/', views.gestor_set_port_mode_api, name='gestor_set_port_mode'),
    path('api/logs/live-stream/', views.gestor_live_stream_api, name='gestor_live_stream'),

    # Módulo de Agendamentos de Salas
    path('schedules/', views.gestor_schedules_view, name='gestor_schedules'),
    path('schedules/create/', views.gestor_schedule_create_view, name='gestor_schedule_create'),
    path('schedules/<int:schedule_id>/edit/', views.gestor_schedule_edit_view, name='gestor_schedule_edit'),
    path('schedules/<int:schedule_id>/toggle/', views.gestor_schedule_toggle_view, name='gestor_schedule_toggle'),
    path('schedules/<int:schedule_id>/delete/', views.gestor_schedule_delete_view, name='gestor_schedule_delete'),
    path('schedules/api/run-check/', views.gestor_schedule_run_check_api, name='gestor_schedule_run_check'),

    # API de Integração Externa (PIJ_sys)
    path('api/integration/rooms/', api_integration.integration_rooms_list_api, name='integration_rooms_list'),
    path('api/integration/rooms/<int:port_id>/set-mode/', api_integration.integration_room_set_mode_api, name='integration_room_set_mode'),
    path('api/integration/schedules/', api_integration.integration_schedules_list_api, name='integration_schedules_list'),
    path('api/integration/schedules/create/', api_integration.integration_schedule_create_api, name='integration_schedule_create'),
    path('api/integration/schedules/<int:schedule_id>/edit/', api_integration.integration_schedule_edit_api, name='integration_schedule_edit'),
    path('api/integration/schedules/<int:schedule_id>/toggle/', api_integration.integration_schedule_toggle_api, name='integration_schedule_toggle'),
    path('api/integration/schedules/<int:schedule_id>/delete/', api_integration.integration_schedule_delete_api, name='integration_schedule_delete'),
    path('api/integration/schedules/run-check/', api_integration.integration_schedule_run_check_api, name='integration_schedule_run_check'),
]
