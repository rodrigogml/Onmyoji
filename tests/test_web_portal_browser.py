"""Valida atualizações locais pela Web UI em um navegador Chromium isolado."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time

import pytest

from tests.web_chromium import run_browser_check
from tests.web_admin_http import create_admin, new_browser, sign_in


ROOT = Path(__file__).resolve().parents[1]
PYTHON_BRIDGE = """
import hmac
import json
from pathlib import Path
import sys
import time

root = Path(sys.argv[2])
action = sys.argv[3]
data = json.load(sys.stdin)
directory = root / 'tmp'
active_file = directory / 'active-version'
catalog_file = directory / 'accounts.json'
tunnel_operation_file = directory / 'tunnel-operation.json'
active = active_file.read_text(encoding='utf-8') if active_file.exists() else '2026.10.0'
hostname = 'apps.exemplo.test'
catalog = json.loads(catalog_file.read_text(encoding='utf-8')) if catalog_file.exists() else {'revision': 3, 'accounts': [], 'zones': []}
accounts = catalog['accounts']
zones = catalog['zones']
tunnels = catalog.get('tunnels', [])
revision = catalog['revision']
account_entry_path = 'Shikigami/Serviço/Cloudflare:Conta:{alias}'
zone_entry_path = 'Shikigami/Serviço/Cloudflare:Zona:{domain}'
fixture_api_token = 'browser-fixture-cloudflare-0123456789abcdef'
fixture_keepass_ticket = '1893456000.' + 'd' * 64 + '.' + 'e' * 64
paths = {version: str(directory / version / 'cloudflared.exe') for version in ('2026.9.1', '2026.10.0', '2026.11.0')}
route_zones = [
    {'alias': alias, 'domain': domain, 'account': 'equipe-nova', 'zone_id': digit * 32, 'credential_source': 'account'}
    for alias, domain, digit in [('zona-tuneis', 'tuneis.exemplo.test', '7'), ('zona-hospedagem', 'hospedagem.exemplo.test', '8')]
] if any(account['alias'] == 'equipe-nova' for account in accounts) else []
remote_tunnel = {'name': 'Túnel remoto ' + 'x' * 42, 'tunnel_id': '12345678-abcd-4321-abcd-123456789abc',
                 'config_src': 'cloudflare', 'status': 'unknown'}
protected_tunnel = {'name': 'Publicação protegida', 'tunnel_id': '23456789-abcd-4321-abcd-123456789abc',
                    'config_src': 'cloudflare', 'status': 'healthy', 'reserved': True,
                    'delete_blocker': 'Este túnel está reservado para Mini Apps.'}
managed_tunnel = {'name': 'Túnel gerenciado pelo daemon', 'tunnel_id': '34567890-abcd-4321-abcd-123456789abc',
                  'config_src': 'cloudflare', 'status': 'inactive', 'local_alias': 'teste',
                  'delete_blocker': 'Túnel cadastrado no daemon.'}
connected_tunnel = {'name': 'Túnel externo conectado', 'tunnel_id': '45678901-abcd-4321-abcd-123456789abc',
                    'config_src': 'cloudflare', 'status': 'healthy',
                    'delete_blocker': 'Túnel com conexões ativas.'}
dns_operation = 'd' * 32
delete_remote_operation = 'e' * 32
prepare_remote_delete_operation = '8' * 32
cleanup_remote_connections_operation = '9' * 32
remote_delete_ticket = 'f' * 32
remote_cleanup_ticket = 'a' * 32
connected_check_file = directory / 'remote-connected-check-count'

def write_catalog():
    catalog['revision'] += 1
    catalog_file.write_text(json.dumps(catalog), encoding='utf-8')

if action == 'status':
    binary_available = not (directory / 'cloudflared-unavailable').exists()
    accounts_with_zones = {zone['account'] for zone in [*zones, *route_zones]}
    management = {'revision': revision, 'gateway': {'hostname': hostname, 'reserved': True},
                  'accounts': [record | {'can_delete': record['alias'] not in accounts_with_zones} for record in accounts],
                  'zones': [*zones, *route_zones], 'tunnels': tunnels, 'cloudflared_available': binary_available}
    if accounts:
        management['tunnels'] = [{'alias': 'teste', 'name': 'Túnel de teste', 'account': accounts[0]['alias'],
                                  'running': binary_available, 'last_error': 'O conector perdeu a conexão de teste.'}, *tunnels]
    result = {'settings': {'managed_version': active}, 'revision': 'a' * 64, 'vault_profiles': ['local', 'equipe'],
              'account_entry_path_template': account_entry_path, 'zone_entry_path_template': zone_entry_path,
              'install_directory': str(directory), 'active_binary': paths[active], 'active_binary_version': active,
              'active_binary_available': binary_available, 'active_binary_source': 'managed', 'management': management,
              'active_binary_revision': 'b' * 64 if binary_available else '',
              'managed_installed': binary_available, 'managed_uninstall_blocked': binary_available,
              'tunnel': {'cloudflared_available': binary_available, 'running': binary_available, 'connected': binary_available},
              'daemon_running': True}
elif action == 'list_tunnels':
    assert data == {'account': 'equipe-nova'}
    inventory_seen = directory / 'remote-tunnel-inventory-seen'
    if not inventory_seen.exists():
        remote_tunnels = [
            {'name': row['name'], 'tunnel_id': row['tunnel_id'], 'config_src': row['config_src'],
             'reserved': row.get('reserved', False)}
            for row in (remote_tunnel, protected_tunnel, connected_tunnel)
        ]
        remote_tunnels[0]['local_alias'] = 'homonimo-obsoleto'
        inventory_seen.touch()
        verified_links = {}
    else:
        remote_tunnels = [protected_tunnel, managed_tunnel, connected_tunnel]
        if not (directory / 'remote-tunnel-deleted').exists():
            remote_tunnels.insert(0, remote_tunnel)
        verified_links = {'local_links_verified': True}
    result = {'state': 'succeeded', 'result': {'account': data['account'], 'tunnels': remote_tunnels, **verified_links}}
elif action in {'list_dns_records', 'prepare_remote_tunnel_delete', 'cleanup_remote_tunnel_connections', 'delete_remote_tunnel'}:
    if action == 'list_dns_records':
        assert data == {'zone': 'zona-tuneis', 'query': 'api', 'record_type': data['record_type'], 'page': data['page']}
        assert data['record_type'] in {'', 'CNAME'} and data['page'] in {1, 2}
        assert data['page'] == 1 or not data['record_type']
        operation = dns_operation
    elif action == 'prepare_remote_tunnel_delete':
        assert data == {'account': 'equipe-nova', 'tunnel_id': data['tunnel_id']}
        assert data['tunnel_id'] in {remote_tunnel['tunnel_id'], connected_tunnel['tunnel_id']}
        if data['tunnel_id'] == connected_tunnel['tunnel_id']:
            previous = int(connected_check_file.read_text(encoding='utf-8')) if connected_check_file.exists() else 0
            connected_check_file.write_text(str(previous + 1), encoding='utf-8')
        operation = prepare_remote_delete_operation
    elif action == 'cleanup_remote_tunnel_connections':
        assert data == {'account': 'equipe-nova', 'tunnel_id': connected_tunnel['tunnel_id'],
                        'cleanup_ticket': remote_cleanup_ticket, 'confirm': True}
        operation = cleanup_remote_connections_operation
    else:
        assert data == {'account': 'equipe-nova', 'tunnel_id': remote_tunnel['tunnel_id'],
                        'delete_ticket': remote_delete_ticket, 'confirm': True}
        operation = delete_remote_operation
    tunnel_operation_file.write_text(json.dumps(data), encoding='utf-8')
    result = {'operation_id': operation, 'state': 'queued', 'progress': 'Consultando a Cloudflare'}
elif action == 'management_operation_status' and data['operation_id'] in {
    dns_operation, prepare_remote_delete_operation, cleanup_remote_connections_operation, delete_remote_operation,
}:
    params = json.loads(tunnel_operation_file.read_text(encoding='utf-8'))
    if data['operation_id'] == dns_operation:
        records = [
            {'name': 'api.tuneis.exemplo.test', 'type': 'A', 'content': '192.0.2.10', 'ttl': 60, 'proxied': False},
            {'name': 'api-admin.tuneis.exemplo.test', 'type': 'CNAME',
             'content': remote_tunnel['tunnel_id'] + '.cfargotunnel.com', 'ttl': 1, 'proxied': True},
        ] if params['page'] == 1 else [
            {'name': 'api-mail.tuneis.exemplo.test', 'type': 'TXT', 'content': 'v=spf1 -all', 'ttl': 600, 'proxied': False},
        ]
        filtered = [record for record in records if not params['record_type'] or record['type'] == params['record_type']]
        contents = {**params, 'domain': 'tuneis.exemplo.test', 'account': 'equipe-nova',
                    'has_next': params['page'] == 1 and not params['record_type'], 'records': filtered}
    elif data['operation_id'] == prepare_remote_delete_operation:
        if params['tunnel_id'] == connected_tunnel['tunnel_id']:
            if connected_check_file.read_text(encoding='utf-8') == '2':
                result = {'operation_id': data['operation_id'], 'state': 'failed', 'error_code': 'cloudflare_api',
                          'error': 'A Cloudflare recusou a consulta dos conectores. Confira as permissões do token.'}
                print(json.dumps({'ok': True, 'data': result}))
                sys.exit(0)
            contents = {**params, 'name': connected_tunnel['name'], 'status': 'healthy', 'connector_count': 1,
                        'blocked_reason': 'O túnel tem conexões ativas. Encerre os conectores antes de excluir.',
                        'cleanup_ticket': remote_cleanup_ticket}
        else:
            contents = {**params, 'name': remote_tunnel['name'], 'delete_ticket': remote_delete_ticket}
    elif data['operation_id'] == cleanup_remote_connections_operation:
        contents = {'account': params['account'], 'tunnel_id': params['tunnel_id'],
                    'name': connected_tunnel['name'], 'status': 'down', 'delete_ticket': 'b' * 32}
    else:
        (directory / 'remote-tunnel-deleted').touch()
        contents = {'account': params['account'], 'tunnel_id': params['tunnel_id'],
                    'name': remote_tunnel['name'], 'deleted': True}
    result = {'operation_id': data['operation_id'], 'state': 'succeeded', 'result': contents}
elif action == 'diagnose_executable':
    time.sleep(0.65)
    result = {'checks': [{'label': f'Plataforma {index}', 'state': 'ok', 'detail': 'cloudflared fixture'}
                         for index in range(1, 31)]}
elif action == 'inspect_binary':
    if data.get('path'):
        print(json.dumps({'ok': False, 'error': {'code': 'invalid_executable', 'message': 'O executável de teste não é válido.'}}))
        sys.exit(2)
    time.sleep(0.65)
    result = {'path': '', 'latest_error': 'A release oficial não pôde ser consultada no teste.',
              'candidates': [{'executable': paths[version], 'version': version, 'source': 'managed',
                              'selectable': True, 'previous': version == '2026.9.1', 'active': version == active}
                             for version in ('2026.10.0', '2026.9.1')]}
elif action == 'use_binary':
    assert data['confirm'] is True and data['path'] == paths['2026.9.1']
    result = {'operation_id': 'b' * 32, 'state': 'queued', 'progress': 'Selecionando a versão anterior'}
elif action == 'update_binary':
    assert data == {'confirm': True, 'binary_revision': 'b' * 64}
    time.sleep(1)
    result = {'operation_id': 'c' * 32, 'state': 'queued', 'progress': 'Atualização em andamento'}
elif action in {'test_zone_credentials', 'save_zone'}:
    assert data['revision'] == revision
    key = 'zona-exemplo-test'
    if action == 'test_zone_credentials' and 'domain' not in data:
        assert data.keys() == {'revision', 'alias'} and data['alias'] == zones[0]['alias']
        domain = zones[0]['domain']
        source = zones[0]['credential_source']
        path = zones[0].get('credential_entry_path')
    else:
        domain = data['domain'].lower().removesuffix('.')
        assert domain == 'zona.exemplo.test' and data['zone_id'] == '6' * 32
        assert data['account'] == 'equipe-nova'
        account = next(record for record in accounts if record['alias'] == data['account'])
        assert data.get('alias', '') == (key if zones else '')
        source = data['credential_source']
        if source == 'account':
            assert not {'credential_profile', 'credential_path_mode', 'credential_entry_path'} & data.keys()
            profile, path = account['credential_profile'], account['credential_entry_path']
        else:
            assert source == 'zone' and data['credential_profile'] == 'local'
            profile = data['credential_profile']
            if data['credential_path_mode'] == 'standard':
                assert 'credential_entry_path' not in data
                path = zone_entry_path.format(domain=domain)
            else:
                assert data['credential_path_mode'] == 'custom'
                path = data['credential_entry_path']
                assert path in {'/Equipe/Cloudflare:Zona customizada', '/Equipe/Cloudflare:Acesso negado',
                                '/Equipe/Cloudflare:Entrada ausente'}
    if action == 'test_zone_credentials':
        assert 'confirm' not in data
        if 'domain' in data and path == '/Equipe/Cloudflare:Entrada ausente':
            reason = ('A entrada KeePass da zona não foi encontrada. Cadastre o API Token no campo Senha dessa entrada '
                      'ou marque Personalizar entrada para selecionar uma existente. A entrada da conta também serve '
                      'se o token autorizar a leitura da zona e do DNS.')
            print(json.dumps({'ok': False, 'error': {'code': 'credential_entry_not_found', 'message': reason}}))
            raise SystemExit
        result = {'authenticated': True, 'dns_read': True, 'domain': domain, 'credential_source': source}
    else:
        assert data['confirm'] is True
        if path == '/Equipe/Cloudflare:Acesso negado':
            print(json.dumps({'ok': False, 'error': {'code': 'zone_access_denied', 'message': 'Acesso de teste à zona negado.'}}))
            raise SystemExit
        record = {'alias': key, 'domain': domain, 'account': data['account'], 'zone_id': data['zone_id'], 'credential_source': source}
        if source == 'zone':
            record.update(credential_profile=profile, credential_entry_path=path)
        zones[:] = [record]
        write_catalog()
        result = {'saved': True, 'revision': catalog['revision']}
elif action == 'delete_zone':
    assert data == {'revision': revision, 'alias': 'zona-exemplo-test', 'confirm': True}
    assert len(zones) == 1 and zones[0]['alias'] == data['alias']
    zones.clear()
    write_catalog()
    result = {'alias': data['alias'], 'deleted': True, 'revision': catalog['revision']}
elif action == 'register_tunnel':
    assert data['revision'] == revision and data['confirm'] is True
    zone = next(zone for zone in route_zones if zone['alias'] == data['zone'])
    destination = data['destination_type']
    hostname = data['hostname_label'].lower() + '.' + zone['domain']
    if any(tunnel['hostname'] == hostname for tunnel in tunnels):
        print(json.dumps({'ok': False, 'error': {
            'code': 'hostname_in_use', 'message': 'O hostname já está vinculado a outro cadastro de túnel Cloudflare.',
        }}))
        raise SystemExit
    if destination == 'forward':
        assert data['destination_url'] == 'http://origem.exemplo.test:8080'
        conflict = directory / 'tunnel-revision-changed'
        if not conflict.exists():
            conflict.touch()
            write_catalog()
            print(json.dumps({'ok': False, 'error': {'code': 'stale_catalog', 'message': 'O catálogo mudou durante o cadastro.'}}))
            raise SystemExit
    else:
        assert destination == 'instance' and 'destination_url' not in data
    tunnel = {'alias': hostname.replace('.', '-'), 'name': hostname, 'hostname': hostname,
              'hostname_label': data['hostname_label'].lower(), 'zone': zone['alias'],
              'account': zone['account'], 'destination_type': destination, 'configuration_pending': True,
              'tunnel_id': '', 'enabled': False, 'active': False, 'operational_state': 'pending'}
    if destination == 'forward':
        tunnel['destination_url'] = data['destination_url']
    catalog['tunnels'] = [*tunnels, tunnel]
    write_catalog()
    result = {'registered': True, 'alias': tunnel['alias'], 'hostname': hostname}
elif action in {'update_tunnel', 'set_tunnel_active', 'test_registered_tunnel', 'repair_registered_tunnel', 'delete_registered_tunnel'}:
    assert data['revision'] == revision and data['alias'] == 'painel-hospedagem-exemplo-test'
    assert any(tunnel['alias'] == data['alias'] for tunnel in tunnels)
    if action == 'test_registered_tunnel':
        assert data.keys() == {'alias', 'revision'}
    else:
        assert data['confirm'] is True
        if action == 'set_tunnel_active':
            assert type(data['active']) is bool
        if action == 'update_tunnel':
            assert data['hostname_label'] == 'painel-equipe' and data['zone'] == 'zona-tuneis'
            assert data['destination_type'] == 'forward' and data['destination_url'] == 'http://nova-origem.exemplo.test:9090'
        if action == 'repair_registered_tunnel':
            assert data.keys() == {'alias', 'revision', 'confirm', 'repair_id'} and data['repair_id'] == 'c' * 32
    operation = {'update_tunnel': '2', 'set_tunnel_active': '3' if data.get('active') else '4',
                 'test_registered_tunnel': '5', 'delete_registered_tunnel': '6', 'repair_registered_tunnel': '7'}[action] * 32
    tunnel_operation_file.write_text(json.dumps({'operation_id': operation, 'action': action, 'params': data}), encoding='utf-8')
    result = {'operation_id': operation, 'state': 'queued', 'progress': 'Operação de túnel em andamento'}
elif action == 'management_operation_status':
    operation = json.loads(tunnel_operation_file.read_text(encoding='utf-8'))
    assert data == {'operation_id': operation['operation_id']}
    params = operation['params']
    tunnel = next(tunnel for tunnel in tunnels if tunnel['alias'] == params['alias'])
    result = {'operation_id': data['operation_id'], 'state': 'succeeded'}
    if operation['action'] == 'test_registered_tunnel':
        if not operation.get('running'):
            operation['running'] = True
            tunnel_operation_file.write_text(json.dumps(operation), encoding='utf-8')
            result = {'operation_id': data['operation_id'], 'state': 'running', 'progress': 'Verificando a origem e o DNS'}
        else:
            result['result'] = {'alias': tunnel['alias'], 'hostname': tunnel['hostname'], 'revision': revision, 'checks': [
                {'label': 'Origem HTTP(S)', 'state': 'ok', 'detail': 'A origem de teste respondeu.'},
                {'label': 'Ingress e DNS', 'state': 'ok', 'detail': 'Ingress e CNAME confirmados.'},
                {'label': 'HTTPS público', 'state': 'pending', 'detail': 'Aguardando HTTPS público.',
                 'repairs': [{'repair_id': 'c' * 32, 'label': 'Reiniciar conector',
                              'detail': 'Reinicia apenas o conector do hostname selecionado.'}]},
            ]}
            tunnel.update(operational_state='degraded', operational_error='A origem de teste está instável.')
            catalog_file.write_text(json.dumps(catalog), encoding='utf-8')
    elif operation['action'] == 'repair_registered_tunnel':
        tunnel.update(operational_state='active')
        tunnel.pop('operational_error', None)
        write_catalog()
        result['result'] = {'alias': tunnel['alias'], 'hostname': tunnel['hostname'], 'revision': catalog['revision'], 'checks': [
            {'label': 'HTTPS público', 'state': 'ok', 'detail': 'HTTPS confirmado após reiniciar o conector.'},
        ]}
    else:
        if operation['action'] == 'update_tunnel':
            zone = next(zone for zone in route_zones if zone['alias'] == params['zone'])
            tunnel.update(hostname=params['hostname_label'] + '.' + zone['domain'], hostname_label=params['hostname_label'],
                          zone=zone['alias'], destination_type=params['destination_type'], destination_url=params['destination_url'])
        elif operation['action'] == 'set_tunnel_active':
            active = params['active']
            tunnel.update(active=active, enabled=active, operational_state='active' if active else 'inactive',
                          configuration_pending=False, tunnel_id='d' * 32)
            tunnel.pop('operational_error', None)
        else:
            tunnels.remove(tunnel)
        catalog['tunnels'] = tunnels
        write_catalog()
        result['result'] = {'alias': tunnel['alias'], 'hostname': tunnel['hostname'], 'active': tunnel['active'],
                            'deleted': operation['action'] == 'delete_registered_tunnel'}
elif action in {'test_saved_account', 'delete_account'} or action == 'save_account' and 'credential_mode' not in data:
    assert data['revision'] == revision and not data.get('account_id') and not data.get('api_token')
    record = next(account for account in accounts if account['alias'] == data['alias'])
    if action == 'test_saved_account':
        assert 'confirm' not in data
        if 'credential_profile' in data or 'credential_entry_path' in data:
            assert data['credential_profile'] == 'local' and data['credential_entry_path'] == 'Equipe/Cloudflare:Atualizada'
        result = {'authenticated': True, 'token_status': 'active'}
    elif action == 'save_account':
        assert data['confirm'] is True and record['alias'] == 'equipe-validada'
        assert data['credential_profile'] == 'local'
        if data['credential_entry_path'] == 'Equipe/Cloudflare:Indisponível':
            print(json.dumps({'ok': False, 'error': {'code': 'invalid_entry_path', 'message': 'Entrada de teste indisponível.'}}))
            raise SystemExit
        assert data['credential_entry_path'] == 'Equipe/Cloudflare:Atualizada'
        record.update({key: data[key] for key in ('credential_profile', 'credential_entry_path')})
        write_catalog()
        result = {'saved': True, 'revision': catalog['revision']}
    else:
        assert data['confirm'] is True
        if record['alias'] == 'equipe-nova':
            print(json.dumps({'ok': False, 'error': {'code': 'account_in_use', 'message': 'A conta de teste está em uso.'}}))
            raise SystemExit
        assert data['delete_keepass'] is (record['alias'] == 'equipe-validada')
        accounts.remove(record)
        write_catalog()
        result = {'deleted': True, 'keepass_deleted': data['delete_keepass'], 'revision': catalog['revision']}
elif action in {'validate_account_keepass', 'test_account_credentials', 'save_account'}:
    assert data['revision'] == revision
    assert len(bytes.fromhex(data['confirmation_key'])) == 32
    assert data['credential_profile'] == 'equipe'
    occupied = data['alias'] in {'equipe-nova', 'equipe-do-cofre'}
    if data['alias'] == 'equipe-nova':
        assert data['credential_path_mode'] == 'custom'
        assert data['credential_entry_path'] == 'Equipe/Operações/Cloudflare:TokenDeTúneis'
        path = data['credential_entry_path']
    else:
        assert data['alias'] in {'equipe-validada', 'equipe-do-cofre'}
        assert data['credential_path_mode'] == 'standard' and not data.get('credential_entry_path')
        path = account_entry_path.format(alias=data['alias'])
    if action == 'validate_account_keepass':
        assert not {'confirm', 'account_id', 'api_token', 'credential_mode', 'keepass_ticket'} & data.keys()
        print(json.dumps({'ok': True, 'data': {'alias': data['alias'], 'credential_entry_path': path,
              'has_values': occupied, 'can_reuse': occupied, 'keepass_ticket': fixture_keepass_ticket}}))
        raise SystemExit
    assert data['keepass_ticket'] == fixture_keepass_ticket
    if data['alias'] == 'equipe-do-cofre':
        assert data['credential_mode'] == 'existing' and not data.get('account_id') and not data.get('api_token')
        account_id = '5' * 32
        verified = True
    else:
        assert data['credential_mode'] == ('replace' if occupied else 'provided')
        assert data['account_id'] == ('3' if occupied else '4') * 32
        account_id = data['account_id']
        verified = data['api_token'] == fixture_api_token
    account = {'alias': data['alias'], 'account_id': account_id, 'credential_profile': data['credential_profile'], 'credential_entry_path': path}
    reason = 'O API Token de teste não tem acesso à conta.'
    if action == 'test_account_credentials':
        assert 'confirm' not in data
        if not verified:
            print(json.dumps({'ok': False, 'error': {'code': 'cloudflare_api_error', 'message': reason}}))
            raise SystemExit
        result = {'alias': data['alias'], 'account_id': account_id, 'authenticated': True, 'token_status': 'active'}
    else:
        assert data['confirm'] is True
        key = bytes.fromhex(data.pop('confirmation_key'))
        submitted_ticket = data.pop('confirmation_ticket', '')
        if not verified:
            digest = hmac.digest(key, json.dumps(data, sort_keys=True).encode(), 'sha256').hex()
            ticket = '1893456000.' + digest
            if submitted_ticket != ticket:
                error = {'code': 'confirmation_required', 'message': reason, 'details': {'confirmation_ticket': ticket}}
                if submitted_ticket:
                    error = {'code': 'confirmation_invalid', 'message': 'A confirmação expirou ou foi alterada. Solicite uma nova confirmação.'}
                print(json.dumps({'ok': False, 'error': error}))
                raise SystemExit
        accounts.append(account)
        write_catalog()
        result = {'alias': data['alias'], 'account_id': account_id, 'saved': True, 'verified': verified}
elif action == 'operation_status':
    identifier = data['operation_id']
    assert identifier in {'b' * 32, 'c' * 32}
    failed_poll = directory / 'update-poll-failed'
    if identifier == 'c' * 32 and not failed_poll.exists():
        failed_poll.touch()
        print(json.dumps({'ok': False, 'error': {'code': 'daemon_unavailable', 'message': 'Não foi possível consultar a atualização de teste.'}}))
        raise SystemExit
    update_polled = directory / 'update-polled'
    if identifier == 'c' * 32 and not update_polled.exists():
        update_polled.touch()
        result = {'operation_id': identifier, 'state': 'running', 'progress': 'Validando a atualização de teste'}
    else:
        active = '2026.9.1' if identifier == 'b' * 32 else '2026.11.0'
        active_file.write_text(active, encoding='utf-8')
        result = {'operation_id': identifier, 'state': 'succeeded', 'result': {'version': active}}
else:
    raise AssertionError(action)
print(json.dumps({'ok': True, 'data': result}))
"""
PORTAL_CHECK = r"""
    const hasNotification = (type, text, container = '#portal-notifications') => {
        const selector = container + ' [data-portal-notification=' + type + ']';
        const role = type === 'error' ? '[role=alert]' : '[role=status]';
        return '[...document.querySelectorAll(' + JSON.stringify(selector) + ')].some(notice => notice.getClientRects().length'
            + ' && notice.querySelector(' + JSON.stringify(role) + ')?.textContent.includes(' + JSON.stringify(text) + '))';
    };
    const hasProgress = (selector, text) => {
        return '[...document.querySelectorAll(' + JSON.stringify(selector) + ')].some(status => status.getClientRects().length'
            + ' && status.matches("[role=status]") && status.textContent.includes(' + JSON.stringify(text) + '))';
    };
    const binaryRequests = new Map([['cloudflare:use_binary', 0], ['cloudflare:update_binary', 0], ['cloudflare:install_binary', 0]]);
    const accountSaves = [];
    const keepassRequests = [];
    const accountActions = [];
    const zoneDeletions = [];
    const zoneCredentialActions = [];
    const tunnelRegistrations = [];
    const tunnelActions = [];
    const tunnelPolls = [];
    const tunnelPostSections = [];
    const dnsSearches = [];
    const remoteDeletePreparations = [];
    const remoteConnectionCleanups = [];
    const remoteDeletions = [];
    await command('Network.enable', {maxPostDataSize: 4096});
    socket.addEventListener('message', event => {
        const message = JSON.parse(event.data);
        const request = message.params?.request;
        if (message.method !== 'Network.requestWillBeSent' || request?.method !== 'POST') return;
        const fields = new URLSearchParams(request.postData);
        const action = fields.get('action');
        if (binaryRequests.has(action)) binaryRequests.set(action, binaryRequests.get(action) + 1);
        if (action === 'cloudflare:save_account') accountSaves.push(fields.has('confirmation_ticket'));
        if (['cloudflare:validate_account_keepass', 'cloudflare:test_account_credentials', 'cloudflare:save_account'].includes(action)) {
            keepassRequests.push([action, fields.get('credential_mode'), fields.has('account_id'), fields.has('api_token')]);
        }
        if (action === 'cloudflare:delete_account' || action === 'cloudflare:test_saved_account') {
            accountActions.push([action, fields.get('alias'), fields.get('delete_keepass'), fields.get('credential_entry_path')]);
        }
        if (action === 'cloudflare:delete_zone') zoneDeletions.push([fields.get('alias'), fields.get('revision'), fields.get('confirm')]);
        if (action === 'cloudflare:test_zone_credentials' || action === 'cloudflare:save_zone') {
            zoneCredentialActions.push([action, fields.get('credential_source'), fields.get('credential_profile'),
                fields.get('credential_path_mode'), fields.get('credential_entry_path')]);
        }
        if (action === 'cloudflare:register_tunnel') {
            tunnelRegistrations.push(['revision', 'confirm', 'hostname_label', 'zone', 'destination_type', 'destination_url']
                .map(name => fields.get(name)));
            tunnelPostSections.push(new URL(request.url).search);
        }
        if (['cloudflare:update_tunnel', 'cloudflare:set_tunnel_active', 'cloudflare:test_registered_tunnel',
            'cloudflare:delete_registered_tunnel', 'cloudflare:repair_registered_tunnel'].includes(action)) {
            tunnelActions.push([action, ...['revision', 'alias', 'confirm', 'active', 'hostname_label', 'zone', 'destination_type', 'destination_url', 'repair_id']
                .map(name => fields.get(name))]);
            tunnelPostSections.push(new URL(request.url).search);
        }
        if (action === 'cloudflare:operation_status' && /^[2-7]{32}$/.test(fields.get('operation_id') ?? '')) {
            tunnelPolls.push(fields.get('operation_id'));
            tunnelPostSections.push(new URL(request.url).search);
        }
        if (action === 'cloudflare:list_dns_records') {
            dnsSearches.push(['zone', 'query', 'record_type', 'page', 'confirm'].map(name => fields.get(name)));
        }
        if (action === 'cloudflare:prepare_remote_tunnel_delete') {
            remoteDeletePreparations.push(['account', 'tunnel_id', 'delete_ticket', 'confirm'].map(name => fields.get(name)));
        }
        if (action === 'cloudflare:cleanup_remote_tunnel_connections') {
            remoteConnectionCleanups.push(['account', 'tunnel_id', 'cleanup_ticket', 'confirm'].map(name => fields.get(name)));
        }
        if (action === 'cloudflare:delete_remote_tunnel') {
            remoteDeletions.push(['account', 'tunnel_id', 'delete_ticket', 'confirm'].map(name => fields.get(name)));
        }
    });
    const binaryImpact = 'adotam a nova versão ao reiniciar';
    const confirmBinaryChange = async (triggerSelector, dialog, action) => {
        const trigger = JSON.stringify(triggerSelector);
        const impact = JSON.stringify(dialog + '[open] [data-cloudflare-binary-impacts]');
        const opened = JSON.stringify(dialog + '[open]');
        const cancel = JSON.stringify(dialog + ' button[data-portal-close-dialog]');
        const submit = JSON.stringify(dialog + ' button[data-cloudflare-binary-confirmation-submit]');

        await evaluate('document.querySelector(' + trigger + ').click()');
        await waitFor('document.querySelector(' + impact + ')?.innerText.includes(' + JSON.stringify(binaryImpact) + ')',
            'A confirmação não informou o impacto sobre o conector em execução.');
        if (binaryRequests.get(action) !== 0) throw new Error('Abrir a confirmação iniciou a alteração do executável.');
        await evaluate('document.querySelector(' + cancel + ').click()');
        await waitFor('!document.querySelector(' + opened + ')', 'Cancelar não fechou a confirmação.');
        if (binaryRequests.get(action) !== 0) throw new Error('Cancelar enviou uma alteração do executável.');

        await evaluate('document.querySelector(' + trigger + ').click()');
        await waitFor('document.querySelector(' + opened + ')', 'A confirmação não voltou a abrir.');
        await evaluate('document.querySelector(' + submit + ').click()');
    };
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const schedule = window.setInterval.bind(window);
        window.setInterval = (callback, delay, ...args) => {
            if (delay === 20000 && callback?.name === 'refreshTunnelHealth') {
                window.testRefreshTunnelHealth = callback;
                return schedule(callback, 120000, ...args);
            }
            return schedule(callback, delay, ...args);
        };
    })()`});
    await command('Emulation.setDeviceMetricsOverride', {width: 1024, height: 560, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=cloudflare&tab=executavel'});
    await waitFor("document.readyState === 'complete' && document.querySelector('#cloudflare-run-executable-diagnostic')", 'A aba Executável não foi aberta.');
    if (!await evaluate(`(() => {
        const update = document.querySelector('#cloudflare-update-binary-trigger');
        const diagnose = document.querySelector('#cloudflare-run-executable-diagnostic');
        const uninstall = document.querySelector('#cloudflare-uninstall-binary-trigger');
        return update?.textContent.trim() === 'Atualizar' && !update.disabled && uninstall?.disabled
            && update.closest('#cloudflare-executable-current') && update.closest('.form-footer') === diagnose?.closest('.form-footer')
            && !document.querySelector('#cloudflare-install-binary-trigger');
    })()`)) {
        throw new Error('Atualizar deve ficar ao lado do diagnóstico, e a desinstalação deve ficar bloqueada com o conector em uso.');
    }
    if (!await evaluate("typeof testRefreshTunnelHealth === 'function'")) {
        throw new Error('A consulta periódica de saúde dos túneis não foi agendada.');
    }
    if (!await evaluate(`['current', 'selection', 'install'].every(name => {
        const header = document.querySelector('#cloudflare-executable-' + name + ' > .panel-header');
        return header && getComputedStyle(header).borderBlockEndWidth === '2px';
    })`)) {
        throw new Error('Os títulos da aba Executável precisam usar a mesma linha dos painéis de cadastro.');
    }
    if (await evaluate("document.querySelector('#portal-notifications [data-portal-notification]') !== null"
        + " || document.querySelector('#cloudflare-executavel').innerText.includes(" + JSON.stringify(binaryImpact) + ")")) {
        throw new Error('Abrir Cloudflare com um conector em execução apresentou um aviso de alteração do executável.');
    }
    await evaluate("window.testPageInstance = 'portal'; window.originalDialog = document.querySelector('#cloudflare-executable-dialog'); document.querySelector('#cloudflare-run-executable-diagnostic').click()");
    await waitFor(hasProgress('#cloudflare-executable-dialog[open] [data-portal-form-loading]', 'Executando diagnóstico'), 'O diagnóstico não mostrou progresso no diálogo aberto.');
    if (await evaluate(hasNotification('info', 'Executando diagnóstico', '#cloudflare-executable-dialog[open] [data-portal-notifications]'))) {
        throw new Error('O diagnóstico apresentou o andamento também em uma notificação.');
    }
    await waitFor("document.querySelector('#cloudflare-executable-dialog[open]')?.textContent.includes('cloudflared fixture')", 'O resultado de diagnóstico não apareceu no diálogo.');
    if (!await evaluate("window.testPageInstance === 'portal' && window.originalDialog.isConnected")) throw new Error('O diagnóstico recarregou a página ou recriou o diálogo.');
    const scroll = await evaluate(`(() => {
        const body = window.originalDialog.querySelector('.portal-dialog-body');
        const {x,y,width,height} = body.getBoundingClientRect();
        const labels = [...body.querySelectorAll('dt')].map(item => item.getBoundingClientRect().left);
        const values = [...body.querySelectorAll('dd')].map(item => item.getBoundingClientRect().left);
        return {x:x+width/2, y:y+Math.min(height/2,40), overflow:body.scrollHeight > body.clientHeight,
                background:document.scrollingElement.scrollTop, aligned:labels.length === 30
                    && Math.max(...labels)-Math.min(...labels) < 1 && Math.max(...values)-Math.min(...values) < 1};
    })()`);
    if (!scroll.overflow || !scroll.aligned) throw new Error('O conteúdo longo precisa rolar com os diagnósticos alinhados.');
    await command('Input.dispatchMouseEvent', {type:'mouseWheel', x:scroll.x, y:scroll.y, deltaX:0, deltaY:480});
    await waitFor("window.originalDialog.querySelector('.portal-dialog-body').scrollTop > 0", 'O conteúdo do diálogo não rolou.');
    await command('Input.dispatchMouseEvent', {type:'mouseWheel', x:5, y:50, deltaX:0, deltaY:480});
    await new Promise(resolve => setTimeout(resolve, 250));
    if (await evaluate("document.scrollingElement.scrollTop") !== scroll.background) throw new Error('O scroll escapou do diálogo e moveu a página.');

    await evaluate("window.originalDialog.close()");
    await evaluate("document.querySelector('#cloudflare-discover-binary-trigger').click()");
    await waitFor(hasProgress('#cloudflare-executable-selection [data-portal-form-loading]', 'Localizando executáveis'), 'A busca não mostrou progresso no cartão de seleção.');
    if (await evaluate(hasNotification('info', 'Localizando executáveis'))) {
        throw new Error('A busca apresentou o andamento também em uma notificação.');
    }
    await waitFor("[...document.querySelectorAll('#cloudflare-select-binary option')].some(option => option.label.includes('Versão anterior'))", 'A lista de executáveis não incluiu a versão anterior.');
    if (await evaluate("document.querySelector('#cloudflare-executable-selection [data-portal-form-loading]')")) {
        throw new Error('O indicador de busca permaneceu após a atualização do cartão.');
    }
    await waitFor(hasNotification('warning', 'A release oficial não pôde ser consultada no teste'), 'O aviso da release indisponível não apareceu nas notificações.');
    const closeWarning = await evaluate(`(async () => {
        window.warningNotice = [...document.querySelectorAll('#portal-notifications [data-portal-notification=warning]')]
            .find(notice => notice.textContent.includes('A release oficial não pôde ser consultada no teste'));
        const button = warningNotice.querySelector('button[data-portal-notification-close]');
        if (!button?.getAttribute('aria-label')) throw new Error('O botão de fechar precisa de um nome acessível.');
        await Promise.all(warningNotice.getAnimations().map(animation => animation.finished));
        const {left, top, width, height} = button.getBoundingClientRect();
        const point = {x:left + width / 2, y:top + height / 2};
        if (!button.contains(document.elementFromPoint(point.x, point.y))) throw new Error('O botão de fechar está encoberto.');
        return point;
    })()`);
    await command('Input.dispatchMouseEvent', {type:'mousePressed', ...closeWarning, button:'left', clickCount:1});
    await command('Input.dispatchMouseEvent', {type:'mouseReleased', ...closeWarning, button:'left', clickCount:1});
    await waitFor("!window.warningNotice.isConnected", 'O botão de fechar não dispensou o aviso.');
    await evaluate("document.querySelector('#cloudflare-discover-binary-trigger').click()");
    await waitFor(hasNotification('warning', 'A release oficial não pôde ser consultada no teste'), 'Uma nova verificação não voltou a informar o aviso descartado.');
    await command('Emulation.setDeviceMetricsOverride', {width: 360, height: 640, deviceScaleFactor: 1, mobile: false});
    if (!await evaluate(`(() => {
        const panel = document.querySelector('#cloudflare-executable-selection');
        const select = panel.querySelector('select[name=path]');
        const discover = panel.querySelector('#cloudflare-discover-binary-trigger');
        const use = panel.querySelector('#cloudflare-select-binary-trigger');
        const panelBounds = panel.getBoundingClientRect();
        const footer = use.closest('footer');
        return footer && footer === discover.closest('footer') && document.querySelector('#cloudflare-run-executable-diagnostic').closest('footer')
            && [select, discover, use].every(control => {
                const bounds = control.getBoundingClientRect();
                return bounds.width > 0 && bounds.left >= panelBounds.left - 1 && bounds.right <= panelBounds.right + 1;
            }) && select.getBoundingClientRect().bottom <= footer.getBoundingClientRect().top + 1
            && document.documentElement.scrollWidth <= innerWidth;
    })()`)) {
        throw new Error('A aba Executável não acomodou os controles e os rodapés na largura compacta.');
    }
    await command('Emulation.setDeviceMetricsOverride', {width: 1024, height: 560, deviceScaleFactor: 1, mobile: false});

    await evaluate(`(() => {
        document.querySelector('#cloudflare-manual-binary').open = true;
        const form = document.querySelector('#cloudflare-inspect-manual-binary');
        form.elements.path.value = 'executavel-invalido-de-teste';
        form.requestSubmit();
    })()`);
    await waitFor(hasNotification('error', 'O executável de teste não é válido'), 'A falha de verificação não apareceu como notificação de erro.');
    await evaluate("document.querySelector('#cloudflare-manual-binary').open = false");
    if (!await evaluate("window.testPageInstance === 'portal' && window.originalDialog.isSameNode(document.querySelector('#cloudflare-executable-dialog'))")) {
        throw new Error('A verificação de executáveis substituiu o diálogo independente ou recarregou a página.');
    }
    await evaluate(`(() => {
        const form = document.querySelector('#cloudflare-select-binary');
        form.elements.path.value = [...form.elements.path.options].find(item => item.label.includes('Versão anterior')).value;
        form.elements.path.dispatchEvent(new Event('change', {bubbles: true}));
    })()`);
    await confirmBinaryChange('#cloudflare-select-binary-trigger', '#cloudflare-use-binary-confirmation', 'cloudflare:use_binary');
    await waitFor("document.querySelector('#cloudflare-executable-current')?.textContent.includes('2026.9.1')", 'A versão anterior não foi selecionada.');
    if (binaryRequests.get('cloudflare:use_binary') !== 1) throw new Error('Confirmar a seleção precisa enviar uma única alteração.');
    await confirmBinaryChange('#cloudflare-update-binary-trigger', '#cloudflare-update-binary-confirmation', 'cloudflare:update_binary');
    await waitFor(hasProgress('#cloudflare-executable-current [data-portal-form-loading]', 'Atualizando cloudflared'), 'A atualização não informou progresso no próprio cartão.');
    await waitFor(hasNotification('error', 'Não foi possível consultar a atualização de teste.'), 'A falha de consulta não apareceu na notificação.');
    await evaluate("document.querySelector('#portal-notifications [data-portal-notification=error] .portal-notification-retry:not([hidden])').click()");
    await waitFor(hasProgress('#cloudflare-executable-current [data-portal-operation-progress]', 'Validando a atualização de teste'), 'O cartão não recebeu o progresso confirmado pelo daemon.');
    if (await evaluate(hasNotification('info', 'Validando a atualização de teste')) ||
        !await evaluate("[...document.querySelectorAll('#cloudflare-executavel [data-portal-poll]')].every(element => element.getClientRects().length === 0)")) {
        throw new Error('A atualização deve apresentar um único andamento e manter o polling silencioso.');
    }
    await waitFor("document.querySelector('#cloudflare-executable-current')?.textContent.includes('2026.11.0')", 'A atualização não alterou a versão em uso.');
    await waitFor(hasNotification('success', '2026.11.0'), 'A atualização concluída não apareceu como notificação de sucesso.');
    if (await evaluate("document.querySelector('#cloudflare-executable-current [data-portal-operation-progress]')")) {
        throw new Error('A atualização manteve um indicador ativo após concluir.');
    }
    if (binaryRequests.get('cloudflare:update_binary') !== 1 || binaryRequests.get('cloudflare:install_binary') !== 0) {
        throw new Error('Confirmar a atualização deve enviar uma única atualização do executável em uso.');
    }
    if (!await evaluate("window.testPageInstance === 'portal' && !document.querySelector('#cloudflare-executavel').textContent.includes('Operações recentes')")) {
        throw new Error('A atualização recarregou o portal ou apresentou operações fora do bloco.');
    }

    await evaluate(`(() => {
        for (const notice of document.querySelectorAll('#portal-notifications [data-portal-notification-close]')) notice.click();
        window.originalDrawer = document.querySelector('#settings-drawer');
        window.sectionRequests = {};
        const originalFetch = window.fetch.bind(window);
        window.restoreSectionFetch = () => { window.fetch = originalFetch; };
        window.fetch = (url, options) => {
            const section = new URL(url, location.href).searchParams.get('section');
            if (options?.method === 'POST' || !['visao-geral', 'skills'].includes(section)) return originalFetch(url, options);
            return new Promise((resolve, reject) => {
                (window.sectionRequests[section] ??= []).push({
                    signal: options.signal,
                    complete: async () => resolve(await originalFetch(url, {...options, signal:undefined})),
                    fail: () => reject(new TypeError('Falha de rede simulada.')),
                });
            });
        };
        window.originalDrawer.querySelector('a[href="?section=visao-geral"]').click();
    })()`);
    const sectionLoading = "document.querySelector('#main-content > [data-portal-section-loading]')";
    const sectionLoadingActive = `${sectionLoading}?.textContent.trim()`;
    await waitFor(`${sectionLoadingActive} && document.querySelector('#portal-view[aria-busy=true]')`,
        'A navegação lenta não indicou o carregamento no corpo da página.');
    const skillsPoint = await evaluate(`(() => {
        const loading = ${sectionLoading};
        if (loading.getBoundingClientRect().height <= 0 || getComputedStyle(document.getElementById('portal-view')).display !== 'none') {
            throw new Error('O indicador deve ocupar o corpo enquanto a seção anterior fica oculta.');
        }
        if (!(loading.matches('[role=status]') || loading.querySelector('[role=status]'))
            || document.querySelector('#portal-notifications [data-portal-notification=info]')) {
            throw new Error('O carregamento deve ser anunciado no corpo sem notificação informativa.');
        }
        window.originalDrawer.querySelector('[data-settings-next]').click();
        const link = window.originalDrawer.querySelector('nav[data-drawer-view=settings]:not([hidden]) a[href="?section=skills"]');
        link.scrollIntoView({block: 'nearest'});
        const {left, top, width, height} = link.getBoundingClientRect();
        const point = {x: left + width / 2, y: top + height / 2};
        if (!link.contains(document.elementFromPoint(point.x, point.y))) throw new Error('O carregamento cobriu o menu.');
        return point;
    })()`);
    await command('Input.dispatchMouseEvent', {type:'mousePressed', ...skillsPoint, button:'left', clickCount:1});
    await command('Input.dispatchMouseEvent', {type:'mouseReleased', ...skillsPoint, button:'left', clickCount:1});
    await waitFor("window.sectionRequests['visao-geral'][0].signal.aborted && window.sectionRequests.skills?.length === 1",
        'O menu não iniciou outra navegação durante o carregamento.');
    await evaluate(`(async () => {
        await window.sectionRequests['visao-geral'][0].complete();
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    })()`);
    await waitFor(`${sectionLoadingActive} && document.querySelector('#portal-view[data-portal-view=cloudflare][aria-busy=true]')`,
        'Uma resposta de seção cancelada interferiu no carregamento atual.');
    await evaluate("window.sectionRequests.skills[0].fail()");
    await waitFor(`!(${sectionLoadingActive}) && document.querySelector('#portal-view[data-portal-view=cloudflare]:not([hidden]):not([aria-busy=true])')`,
        'A falha deixou o carregamento ativo ou ocultou a seção atual.');
    await waitFor(hasNotification('error', 'Não foi possível carregar esta seção'), 'A falha de navegação não apareceu como erro.');
    await evaluate("document.querySelector('#portal-notifications [data-portal-notification=error] .portal-notification-retry:not([hidden])').click()");
    await waitFor("window.sectionRequests.skills.length === 2", 'A notificação de erro não permitiu repetir a navegação.');
    await evaluate("window.sectionRequests.skills[1].complete()");
    await waitFor("location.search === '?section=skills' && document.querySelector('[data-skill-switch]:enabled')", 'A navegação não abriu a página de Skills.');
    await evaluate('window.restoreSectionFetch()');
    if (!await evaluate(`!(${sectionLoadingActive}) && !document.querySelector('#portal-view[aria-busy=true]')
        && window.testPageInstance === 'portal' && window.originalDrawer.isConnected`)) {
        throw new Error('A navegação recriou o portal ou manteve o carregamento ativo após o sucesso.');
    }
    await evaluate("window.oldSkillRevision = document.querySelector('[data-skills-list]').dataset.revision; document.querySelector('[data-skill-switch]').click()");
    await waitFor("document.querySelector('[data-skill-status]')?.textContent.includes('Salvo para a próxima sincronização')", 'O switch de Skills não confirmou a gravação automática.');
    if (!await evaluate("window.testPageInstance === 'portal' && document.querySelector('[data-skill-switch]').checked && !document.querySelector('[data-skills-list] button[type=submit]')")) {
        throw new Error('O salvamento recarregou a página ou não refletiu a configuração da Skill.');
    }
    const staleSkill = await evaluate("(async () => { const r = await fetch('?section=skills&api=publication', {method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':document.querySelector('[data-skills-list]').dataset.csrf}, body:JSON.stringify({skill:'fixture',enabled:false,revision:window.oldSkillRevision})}); return r.status; })()");
    if (staleSkill !== 409) throw new Error('O catálogo aceitou uma revisão desatualizada.');
    const invalidCsrf = await evaluate("(async () => { const r = await fetch('?section=skills&api=publication', {method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':'invalid'}, body:JSON.stringify({skill:'fixture',enabled:false,revision:window.oldSkillRevision})}); return r.status; })()");
    if (invalidCsrf !== 403) throw new Error('A operação JSON aceitou um token CSRF inválido.');

    await evaluate("document.querySelector('#settings-drawer nav[data-drawer-view=settings]:not([hidden]) a[href=\"?section=git\"]').click()");
    await waitFor("location.search === '?section=git' && document.getElementById('form-update:refresh-controls')", 'A navegação não abriu o Git.');
    await waitFor("!document.querySelector('#portal-settings-panel').textContent.includes('Aguardando consulta') && !document.querySelector('[data-update-loading]')", 'A entrada no Git não carregou o estado da atualização.');
    await evaluate(`(() => {
        for (const notice of document.querySelectorAll('#portal-notifications [data-portal-notification-close]')) notice.click();
        const originalFetch = window.fetch.bind(window);
        window.upstreamRequests = [];
        window.fetch = (url, options) => {
            if (options?.body?.get?.('action') !== 'update:refresh') return originalFetch(url, options);
            return new Promise(resolve => window.upstreamRequests.push((reply) =>
                resolve(reply ? Response.json(reply) : originalFetch(url, options))));
        };
    })()`);
    const refreshButton = '#update-refresh-button';
    const refreshIdle = `document.querySelector('${refreshButton}')?.matches(':enabled:not([data-portal-busy])')`;
    await waitFor(refreshIdle, 'A consulta ao upstream não mostrou um botão habilitado.');
    await command('Emulation.setEmulatedMedia', {features: [{name: 'prefers-reduced-motion', value: 'no-preference'}]});
    const buttonSize = `(() => {
        const {width, height} = document.querySelector('${refreshButton}').getBoundingClientRect();
        return [width, height];
    })()`;
    const idleSize = await evaluate(buttonSize);
    const checkUpstreamLoading = async (requests) => {
        await waitFor(`window.upstreamRequests.length === ${requests}
            && document.querySelector('${refreshButton}')?.matches(':disabled[data-portal-busy]')`,
            'A consulta ao upstream não desabilitou o próprio botão.');
        const loading = await evaluate(`(() => {
            const button = document.querySelector('${refreshButton}');
            const {width, height} = button.getBoundingClientRect();
            return {size: [width, height], label: button.innerText.trim(), spinner: button.getAnimations({subtree: true}).length > 0,
                pendingNotice: !!document.querySelector('#portal-notifications [data-portal-notification-pending]')};
        })()`);
        if (loading.label !== 'Verificando…' || !loading.spinner || loading.pendingNotice
            || loading.size.some((value, index) => Math.abs(value - idleSize[index]) > 1)) {
            throw new Error('O carregamento deve aparecer apenas no botão, sem alterar seu tamanho.');
        }
    };
    await evaluate(`(() => {
        const button = document.querySelector('${refreshButton}');
        button.focus();
        button.click();
    })()`);
    await checkUpstreamLoading(1);
    await evaluate(`(() => {
        const button = document.querySelector('${refreshButton}');
        button.click();
        button.form.requestSubmit();
    })()`);
    if (!await evaluate("window.upstreamRequests.length === 1 && !document.querySelector('#portal-notifications [data-portal-notification]')")) {
        throw new Error('Repetir o envio durante a consulta deve manter um único pedido e a pilha de notificações vazia.');
    }
    await evaluate('window.upstreamRequests[0]()');
    await waitFor(`${refreshIdle} && document.querySelector('#portal-notifications [role=alert]')`, 'A falha de consulta ao upstream não restaurou o botão e apresentou o erro.');
    if (!await evaluate(`document.activeElement.matches('${refreshButton}')`)) {
        throw new Error('A atualização dos fragmentos deve devolver o foco ao botão da consulta.');
    }
    const retryUpdate = '#portal-notifications [data-portal-notification=error] .portal-notification-retry:not([hidden])';
    await waitFor('document.querySelector(' + JSON.stringify(retryUpdate) + ')', 'O erro de upstream precisa permitir nova consulta.');
    await evaluate(`document.querySelector(${JSON.stringify(retryUpdate)}).click()`);
    await checkUpstreamLoading(2);
    await evaluate('window.upstreamRequests[1]()');
    await waitFor(`${refreshIdle} && document.querySelector('#portal-notifications [data-portal-notification=error]')`, 'A consulta não pôde ser repetida pela notificação.');
    const gitNotice = await evaluate(`(() => {
        const notes = document.querySelectorAll('#portal-notifications [data-portal-notification=error]');
        const state = document.getElementById('portal-settings-panel');
        const before = state.getBoundingClientRect().top;
        const note = notes[0], copy = note.querySelector('p');
        const result = { count: notes.length, inPanel: state.innerText.includes(copy.innerText),
            position: getComputedStyle(note.parentElement).position, animation: getComputedStyle(note).animationName };
        copy.click();
        return {...result, dismissed: !note.isConnected, shift: state.getBoundingClientRect().top - before};
    })()`);
    if (gitNotice.count !== 1 || gitNotice.inPanel || gitNotice.position !== 'fixed' || !gitNotice.dismissed
        || gitNotice.shift !== 0 || gitNotice.animation !== 'portal-notification-enter') {
        throw new Error('A falha de upstream deve deslizar no topo, uma única vez, e sair ao clicar no texto sem mover a tela.');
    }
    await evaluate(`document.querySelector('${refreshButton}').click()`);
    await checkUpstreamLoading(3);
    await evaluate("window.upstreamRequests[2]({ok: true, message: {kind: 'success', text: 'Consulta ao upstream concluída.'}})");
    await waitFor(`${refreshIdle} && ${hasNotification('success', 'Consulta ao upstream concluída.')}`,
        'Concluir a consulta deve restaurar o botão e notificar o sucesso.');
    if (!await evaluate(`document.querySelector('${refreshButton}').innerText.trim() === 'Consultar upstream'
        && document.querySelectorAll('#portal-notifications [data-portal-notification]').length === 1`)) {
        throw new Error('O estado ocioso deve conservar apenas o resultado da consulta.');
    }
    if (!await evaluate("window.testPageInstance === 'portal' && window.originalDrawer.isConnected")) throw new Error('A consulta Git recarregou o portal.');

    await evaluate("history.back()");
    await waitFor("location.search === '?section=skills' && document.querySelector('[data-skill-switch]:enabled')", 'O histórico não restaurou a aba de Skills.');
    await evaluate("history.back()");
    await waitFor("location.search === '?section=cloudflare&tab=executavel' && document.querySelector('#cloudflare-executable-dialog')", 'O histórico não restaurou o Executável.');
    if (!await evaluate("window.testPageInstance === 'portal' && window.originalDrawer.isConnected")) throw new Error('Voltar no histórico recarregou o portal.');

    await evaluate("document.querySelector('#cloudflare-tab-contas').click()");
    await waitFor("document.querySelector('#cloudflare-include-account')?.checkVisibility()", 'Contas e Zonas não mostrou a inclusão de conta.');
    if (await evaluate("document.querySelector('#cloudflare-contas #cloudflare-hostnames')")) {
        throw new Error('Contas e Zonas ainda mostra o painel Hostnames.');
    }
    if (!await evaluate(`(() => {
        const link = document.querySelector('#cloudflare-contas a[href^="https://developers.cloudflare.com/fundamentals/account/find-account-and-zone-ids/"]');
        return link?.target === '_blank' && link.relList.contains('noopener') && link.relList.contains('noreferrer')
            && !!link.querySelector('[data-external-link-icon]');
    })()`)) throw new Error('O link externo da Cloudflare perdeu a abertura isolada ou o ícone.');
    if (await evaluate("document.querySelector('#cloudflare-contas [value=\"cloudflare:import_gateway\"]')"
        + " || document.querySelector('#cloudflare-contas').textContent.includes('Importar publicação atual')")) {
        throw new Error('Contas e Zonas ofereceu a importação de uma publicação integrada.');
    }
    await command('Emulation.setDeviceMetricsOverride', {width: 360, height: 640, deviceScaleFactor: 1, mobile: false});
    if (!await evaluate(`(() => {
        const button = document.querySelector('#cloudflare-include-account');
        const footer = button.closest('footer');
        const edge = footer.getBoundingClientRect().right - parseFloat(getComputedStyle(footer).paddingRight);
        return Math.abs(edge - button.getBoundingClientRect().right) < 1;
    })()`)) throw new Error('Incluir conta não ficou à direita do rodapé em tela estreita.');
    await command('Emulation.setDeviceMetricsOverride', {width: 1024, height: 560, deviceScaleFactor: 1, mobile: false});

    const registrationDialog = '#cloudflare-include-account-dialog';
    const dialogNotices = registrationDialog + '[open] [data-portal-notifications]';
    const registrationForm = '#cloudflare-account-registration';
    const validateKeePass = '#cloudflare-validate-account-keepass';
    const testAccess = registrationDialog + ' button[value="cloudflare:test_account_credentials"]';
    const saveAccount = registrationDialog + ' button[value="cloudflare:save_account"]';
    const override = registrationDialog + ' [data-cloudflare-account-override]';
    const vaultChoice = registrationDialog + ' [data-cloudflare-account-vault-choice]';
    const replaceCredentials = registrationDialog + ' [data-cloudflare-account-vault-mode="replace"]';
    const keepCredentials = registrationDialog + ' [data-cloudflare-account-vault-mode="existing"]';
    const unverifiedAccount = '#cloudflare-account-record-equipe-nova';
    const credentialError = 'O API Token de teste não tem acesso à conta.';
    const rejectedToken = 'rejected-browser-fixture-0123456789abcdef';
    const validToken = 'browser-fixture-cloudflare-0123456789abcdef';
    const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    const checkCatalogTable = async (rowSelector, identifier) => {
        const result = await evaluate(`(() => {
            const row = document.querySelector(${JSON.stringify(rowSelector)});
            const table = row.closest('.catalog-table-frame > table.catalog-table');
            const panel = table?.closest('.catalog-panel');
            if (!panel) return { framed: false };
            const header = panel.querySelector(':scope > .panel-header');
            const footer = panel.querySelector(':scope > footer');
            const [identifierHeading, actionsHeading] = table.tHead.rows[0].cells;
            const [identifierCell, actionsCell] = row.cells;
            const tableBox = table.getBoundingClientRect();
            const panelBox = panel.getBoundingClientRect();
            const panelStyle = getComputedStyle(panel);
            const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
            const tableInsets = [
                tableBox.left - panelBox.left - parseFloat(panelStyle.borderLeftWidth),
                panelBox.right - tableBox.right - parseFloat(panelStyle.borderRightWidth),
            ];
            const buttons = [...actionsCell.querySelectorAll('.catalog-row-actions .catalog-icon-button')];
            const [edit, test, remove] = buttons;
            const first = buttons[0].getBoundingClientRect();
            const last = buttons.at(-1).getBoundingClientRect();
            const headingBox = actionsHeading.getBoundingClientRect();
            const actionsBox = actionsCell.getBoundingClientRect();
            const actionStyle = getComputedStyle(actionsCell);
            const actionPadding = parseFloat(actionStyle.paddingLeft) + parseFloat(actionStyle.paddingRight);
            const closeEnough = (left, right) => Math.abs(left - right) < 2;
            return {
                framed: tableInsets.every(inset => inset >= 0.25 * rem - 0.5 && inset <= 0.5 * rem + 0.5)
                    && document.documentElement.scrollWidth <= innerWidth,
                separators: getComputedStyle(header).borderBottomWidth === '2px'
                    && getComputedStyle(footer).borderTopWidth === '0px'
                    && [...table.querySelectorAll('th, td')].every(cell => getComputedStyle(cell).borderTopWidth === '0px'
                        && getComputedStyle(cell).borderBottomWidth === '0px'),
                identifier: identifierCell.matches('th[scope=row]') && identifierCell.textContent.trim() === ${JSON.stringify(identifier)}
                    && [identifierHeading, identifierCell].every(cell => ['left', 'start'].includes(getComputedStyle(cell).textAlign))
                    && (innerWidth < 900 || identifierCell.getBoundingClientRect().width > actionsBox.width),
                actions: actionsHeading.textContent.trim() === 'Ações' && ['end', 'right'].includes(getComputedStyle(actionsHeading).textAlign)
                    && closeEnough(headingBox.right - parseFloat(getComputedStyle(actionsHeading).paddingRight), last.right)
                    && closeEnough(actionsBox.width, last.right - first.left + actionPadding),
                controls: buttons.length === 3 && edit.hasAttribute('data-cloudflare-open-dialog')
                    && test.matches('button[type=submit][data-portal-busy-button]') && !!test.querySelector('svg path[d^="M9 3h6"]')
                    && !!test.querySelector('[data-portal-busy-label]') && remove.matches('.danger-button'),
            };
        })()`);
        if (Object.values(result).some(value => !value)) {
            throw new Error('O catálogo de ' + identifier + ' perdeu o padrão de tabela: ' + JSON.stringify(result));
        }
    };
    if (!await evaluate(`document.querySelector('#cloudflare-tab-contas').textContent.trim() === 'Contas e Zonas'
        && !document.querySelector('${registrationForm}').checkVisibility()
        && document.querySelector('${registrationForm}').closest('${registrationDialog}')`)) {
        throw new Error('Contas e Zonas deve iniciar sem formulário de inclusão visível no painel.');
    }
    await click('#cloudflare-include-account');
    await waitFor(`document.querySelector('${registrationDialog}[open]')`, 'Incluir conta não abriu um diálogo.');
    await click(validateKeePass);
    if (keepassRequests.length || !await evaluate(`document.querySelector('${registrationForm} [name=alias]').validity.valueMissing`)) {
        throw new Error('Validar KeePass precisa bloquear um alias vazio.');
    }
    await evaluate(`(() => {
        window.registrationForm = document.querySelector('${registrationForm}');
        window.fillAccountField = (name, value) => {
            const field = registrationForm.elements.namedItem(name);
            field.value = value;
            field.dispatchEvent(new Event('input', {bubbles: true}));
            field.dispatchEvent(new Event('change', {bubbles: true}));
        };
        fillAccountField('alias', '  Equipe Nóva  ');
        fillAccountField('credential_profile', 'local');
    })()`);
    if (!await evaluate(`registrationForm.elements.credential_mode.disabled
        && registrationForm.elements.keepass_ticket.disabled
        && registrationForm.elements.account_id.disabled
        && registrationForm.elements.api_token.disabled
        && registrationForm.elements.api_token.type === 'password'
        && registrationForm.elements.api_token.required && registrationForm.elements.api_token.checkVisibility()
        && registrationForm.elements.credential_path_mode.value === 'standard'
        && !document.querySelector('#cloudflare-customize-account-path').checked
        && registrationForm.elements.credential_entry_path.disabled
        && !registrationForm.querySelector('[readonly]')
        && registrationForm.elements.credential_entry_path.value === 'Shikigami/Serviço/Cloudflare:Conta:equipe-nova'
        && (document.querySelector('${validateKeePass}').compareDocumentPosition(registrationForm.elements.account_id)
            & Node.DOCUMENT_POSITION_FOLLOWING)
        && document.querySelector('${testAccess}').checkVisibility()
        && document.querySelector('${saveAccount}').checkVisibility()
        && document.querySelector('${testAccess}').disabled && document.querySelector('${saveAccount}').disabled
        && document.querySelector('${testAccess}').parentElement === document.querySelector('${saveAccount}').parentElement`)) {
        throw new Error('A entrada padrão deve normalizar o alias e os controles de credencial devem aguardar a validação no KeePass.');
    }

    await click('#cloudflare-customize-account-path');
    if (!await evaluate("registrationForm.elements.credential_path_mode.value === 'custom' && !registrationForm.elements.credential_entry_path.disabled")) {
        throw new Error('A opção Personalizar não tornou editável o caminho do KeePass.');
    }
    await evaluate(`fillAccountField('credential_entry_path', 'Equipe/Operações/Cloudflare:TokenDeTúneis');
        fillAccountField('credential_profile', 'equipe')`);
    await click(validateKeePass);
    await waitFor(`document.querySelector('${vaultChoice}').checkVisibility()`, 'O KeePass não mostrou a escolha para a entrada ocupada.');
    await click(replaceCredentials);
    await waitFor(`registrationForm.elements.alias.value === 'equipe-nova' && registrationForm.elements.credential_mode.value === 'replace'
        && !registrationForm.elements.account_id.disabled && !registrationForm.elements.api_token.disabled
        && registrationForm.elements.account_id.value === '' && registrationForm.elements.api_token.value === ''`,
        'Substituir não liberou os dois campos vazios.');
    await evaluate(`fillAccountField('account_id', '3'.repeat(32)); fillAccountField('api_token', '${rejectedToken}')`);
    const draftIntact = `registrationForm.isConnected && registrationForm.closest('dialog').open
        && registrationForm.elements.alias.value === 'equipe-nova'
        && registrationForm.elements.account_id.value === '3'.repeat(32)
        && registrationForm.elements.credential_profile.value === 'equipe'
        && registrationForm.elements.credential_entry_path.value === 'Equipe/Operações/Cloudflare:TokenDeTúneis'
        && !document.documentElement.outerHTML.includes('${rejectedToken}')`;
    await click(testAccess);
    await waitFor(hasNotification('error', credentialError, dialogNotices), 'O erro do teste de acesso não apareceu no diálogo.');
    if (!await evaluate(draftIntact + ` && !document.querySelector('${override}').checkVisibility()`)) {
        throw new Error('A falha de acesso perdeu o rascunho do diálogo ou expôs o API Token no HTML.');
    }
    await click(dialogNotices + ' [data-portal-notification=error] [data-portal-notification-close]');
    await click(saveAccount);
    const showsCredentialError = `document.querySelector('${override}').checkVisibility()
        && !document.querySelector('${override}').textContent.includes('${credentialError}')
        && ${hasNotification('warning', credentialError, dialogNotices)}`;
    await waitFor(showsCredentialError, 'O salvamento não ofereceu confirmação explícita com o motivo da falha.');
    if (accountSaves.join(',') !== 'false' || await evaluate(`document.querySelector('${unverifiedAccount}')`)
        || await evaluate(hasNotification('error', credentialError, dialogNotices))) {
        throw new Error('O pré-teste gravou a conta, enviou confirmação ou duplicou a mensagem.');
    }
    await click(dialogNotices + ' [data-portal-notification=warning] p');
    await waitFor(`!${hasNotification('warning', credentialError, dialogNotices)} && document.querySelector('${override}').checkVisibility()`,
        'Dispensar o aviso da credencial deve manter a decisão no diálogo.');
    await click(registrationDialog + ' [data-cloudflare-account-override-cancel]');
    await waitFor(`!document.querySelector('${override}').checkVisibility() && (${draftIntact})`,
        'Cancelar deve voltar ao rascunho do cadastro.');
    if (accountSaves.join(',') !== 'false' || await evaluate(`document.querySelector('${unverifiedAccount}')`)) {
        throw new Error('Cancelar enviou uma solicitação ou adicionou a conta.');
    }
    await click(saveAccount);
    await waitFor(showsCredentialError, 'O segundo salvamento não renovou a solicitação de confirmação.');
    await click(registrationDialog + ' [data-cloudflare-account-override-submit]');
    await waitFor(`!document.querySelector('${registrationDialog}[open]') && document.querySelector('${unverifiedAccount}')`,
        'Salvar mesmo assim não fechou o diálogo e atualizou a lista.');
    await waitFor(hasNotification('warning', 'Conta Cloudflare salva sem acesso validado.'), 'O resultado da confirmação explícita não distinguiu o acesso sem validação.');

    const tunnelError = hasNotification('error', 'O conector perdeu a conexão de teste.');
    if (await evaluate(tunnelError)) throw new Error('O cadastro de contas apresentou um erro de conector.');
    await command('Emulation.setDeviceMetricsOverride', {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
    await click('#cloudflare-tab-consultas');
    await waitFor("document.querySelector('#cloudflare-panel-consultas:not([hidden]) #cloudflare-remote-tunnels')?.checkVisibility()",
        'A aba Consultas não exibiu os túneis da Cloudflare.');
    if (await evaluate("document.querySelector('#cloudflare-consultas :is(#cloudflare-origins, #cloudflare-routes)')")) {
        throw new Error('Consultas ainda mostra os painéis de origens ou rotas externas.');
    }
    if (!await evaluate(`(() => {
        const panel = document.querySelector('#cloudflare-remote-tunnels');
        const grid = document.querySelector('#cloudflare-consultas').getBoundingClientRect();
        const box = panel.getBoundingClientRect();
        const style = getComputedStyle(panel);
        return style.gridColumnStart === '1' && style.gridColumnEnd === '-1'
            && Math.abs(box.left - grid.left) < 1 && Math.abs(box.right - grid.right) < 1;
    })()`)) throw new Error('O painel de túneis da Cloudflare não ocupa toda a largura da aba em tela ampla.');
    const remoteTunnelsPanel = '#cloudflare-remote-tunnels';
    const remoteTunnelsTable = remoteTunnelsPanel + ' .data-table-frame > table.data-table';
    await evaluate(`document.querySelector('${remoteTunnelsPanel} select[name=account]').value = 'equipe-nova'`);
    await click(remoteTunnelsPanel + ' button[type=submit]');
    await waitFor(`(() => {
        const table = document.querySelector('${remoteTunnelsTable}');
        return table?.caption?.textContent.trim() === 'Túneis na conta equipe-nova'
            && table.tBodies[0]?.rows[0]?.checkVisibility()
            && table.tBodies[0].rows[0].textContent.includes('Túnel remoto');
    })()`, 'Consultar túneis remotos não mostrou a tabela compartilhada com os resultados.');
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 640, deviceScaleFactor: 1, mobile: false});
    if (!await evaluate(`(() => {
        const table = document.querySelector('${remoteTunnelsTable}');
        const frame = table.parentElement;
        const panel = document.querySelector('${remoteTunnelsPanel}');
        return frame.scrollWidth <= frame.clientWidth + 1 && panel.scrollWidth <= panel.clientWidth + 1
            && panel.getBoundingClientRect().right <= innerWidth + 1;
    })()`)) throw new Error('A tabela de túneis remotos ultrapassou a largura em tela estreita.');
    await command('Emulation.setDeviceMetricsOverride', {width: 1024, height: 560, deviceScaleFactor: 1, mobile: false});

    const dnsForm = '#cloudflare-dns-search';
    const dnsTable = '#cloudflare-remote-dns table';
    const recordsInclude = (...values) => `(() => {
        const table = document.querySelector('${dnsTable}');
        return table && ${JSON.stringify(values)}.every(value => table.textContent.includes(value));
    })()`;
    await evaluate(`(() => {
        const form = document.querySelector('${dnsForm}');
        form.elements.zone.value = 'zona-tuneis';
        form.elements.query.value = 'api';
        form.requestSubmit(form.querySelector('button[type=submit]'));
    })()`);
    await waitFor(recordsInclude('api.tuneis.exemplo.test', '192.0.2.10', 'CNAME', '.cfargotunnel.com'),
        'A busca DNS não apresentou registros A e CNAME.');
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 640, deviceScaleFactor: 1, mobile: false});
    if (!await evaluate(`(() => {
        const panel = document.querySelector('#cloudflare-remote-dns');
        return panel.getBoundingClientRect().right <= innerWidth + 1 && panel.scrollWidth <= panel.clientWidth + 1;
    })()`)) throw new Error('Os resultados DNS alargaram o painel em tela estreita.');
    await command('Emulation.setDeviceMetricsOverride', {width: 1024, height: 560, deviceScaleFactor: 1, mobile: false});
    await click('#cloudflare-dns-page-next');
    await waitFor(recordsInclude('api-mail.tuneis.exemplo.test', 'TXT', 'v=spf1 -all'),
        'A segunda página DNS não apresentou os próximos registros filtrados.');
    await evaluate(`(() => {
        const form = document.querySelector('${dnsForm}');
        form.elements.record_type.value = 'CNAME';
        form.requestSubmit(form.querySelector('button[type=submit]'));
    })()`);
    await waitFor(recordsInclude('api-admin.tuneis.exemplo.test', 'CNAME'),
        'Pesquisar pelo tipo CNAME não retornou o registro filtrado.');
    if (!await evaluate(`!document.querySelector('${dnsTable}').textContent.includes('192.0.2.10')
        && !document.querySelector('${dnsTable}').textContent.includes('v=spf1 -all')
        && document.querySelector('${dnsForm}').elements.query.value === 'api'
        && window.testPageInstance === 'portal'`)) {
        throw new Error('Mudar o tipo não preservou a busca DNS e a navegação AJAX.');
    }
    const inventoryId = '12345678-abcd-4321-abcd-123456789abc';
    const connectedInventoryId = '45678901-abcd-4321-abcd-123456789abc';
    const remoteDeleteButton = '#cloudflare-delete-remote-tunnel-' + inventoryId;
    const remoteDeleteDialog = '#cloudflare-remote-delete-dialog';
    const remoteDeleteConfirmation = '#cloudflare-remote-delete-confirmation';
    const remoteDeleteSubmit = remoteDeleteDialog + ' button[form="cloudflare-delete-remote-tunnel-form"]';
    const remoteDeleteRecheck = '#cloudflare-remote-delete-recheck';
    const remoteCleanupForm = '#cloudflare-remote-cleanup-form';
    const remoteCleanupSubmit = '#cloudflare-remote-cleanup-submit';
    const remoteCleanupConfirmation = remoteCleanupForm + ' input[type="checkbox"][name="confirm"]';
    const remoteDeleteReady = `document.querySelector('${remoteDeleteDialog}[open] ${remoteDeleteConfirmation}')?.textContent.includes('Túnel remoto')
        && document.querySelector('${remoteDeleteDialog} #cloudflare-delete-remote-tunnel-form')?.checkVisibility()
        && document.querySelector('${remoteDeleteSubmit}:enabled')?.checkVisibility()`;
    if (await evaluate("document.querySelector('#cloudflare-delete-remote-tunnel-23456789-abcd-4321-abcd-123456789abc:enabled')")) {
        throw new Error('A publicação protegida ofereceu uma ação de exclusão.');
    }
    if (!await evaluate(`document.querySelector('${remoteDeleteButton}:enabled')?.closest('tr').textContent.includes('Não informado')`)) {
        throw new Error('O inventário antigo, sem estado ou ticket e com um alias homônimo, ocultou a ação do túnel externo.');
    }
    await click('#cloudflare-delete-remote-tunnel-' + connectedInventoryId);
    const connectedTunnelBlocked = `document.querySelector('${remoteDeleteDialog}[open] ${remoteDeleteConfirmation}')?.textContent.includes('O túnel tem conexões ativas.')
        && document.querySelector('${remoteDeleteRecheck}:enabled')?.checkVisibility()
        && document.querySelector('${remoteCleanupSubmit}')?.checkVisibility()`;
    await waitFor(connectedTunnelBlocked, 'O diálogo não explicou as conexões ativas nem ofereceu opções.');
    if (await evaluate(`document.querySelector('${remoteDeleteSubmit}:enabled')?.checkVisibility()
        || !document.querySelector('${remoteCleanupConfirmation}')?.required
        || document.querySelector('${remoteCleanupConfirmation}')?.checked`)) {
        throw new Error('O túnel conectado ofereceu exclusão ou desconexão sem confirmação.');
    }
    await click(remoteDeleteRecheck);
    const remoteCheckError = 'A Cloudflare recusou a consulta dos conectores. Confira as permissões do token.';
    await waitFor(`document.querySelector('${remoteDeleteDialog}[open] ${remoteDeleteConfirmation}')?.textContent.includes('${remoteCheckError}')
        && [...document.querySelectorAll('${remoteDeleteDialog} button[data-portal-close-dialog]')]
            .some(button => button.checkVisibility() && button.textContent.trim() === 'Fechar')`,
        'A falha da nova consulta não apareceu no diálogo com a ação Fechar.');
    if (await evaluate(hasNotification('error', remoteCheckError))
        || await evaluate(`document.querySelector('${remoteDeleteSubmit}:enabled')?.checkVisibility()
            || document.querySelector('${remoteCleanupSubmit}:enabled')?.checkVisibility()`)) {
        throw new Error('A falha duplicou a notificação ou manteve uma operação destrutiva disponível.');
    }
    await click(remoteDeleteDialog + ' [data-portal-close-dialog]');
    await click('#cloudflare-delete-remote-tunnel-' + connectedInventoryId);
    await waitFor(connectedTunnelBlocked, 'A confirmação não permitiu consultar o túnel novamente após a falha.');
    await click(remoteCleanupConfirmation);
    await click(remoteCleanupSubmit);
    await waitFor(`document.querySelector('${remoteDeleteDialog}[open] ${remoteDeleteConfirmation}')?.textContent.includes('Túnel externo conectado')
        && document.querySelector('${remoteDeleteSubmit}:enabled')?.checkVisibility()`,
        'Desconectar os conectores não abriu uma confirmação separada de exclusão.');
    if (remoteDeletions.length) throw new Error('A desconexão solicitou a exclusão antes de confirmação separada.');
    await click(remoteDeleteDialog + ' [data-portal-close-dialog]');
    await click(remoteDeleteButton);
    await waitFor(remoteDeleteReady, 'A consulta de segurança não preparou a confirmação do túnel externo da lista antiga.');
    await click(remoteDeleteDialog + ' [data-portal-close-dialog]');
    await waitFor(`!document.querySelector('${remoteDeleteDialog}[open]') && document.querySelector('${remoteDeleteButton}')`,
        'Cancelar a confirmação removeu a ação de exclusão remota.');
    if (remoteDeletions.length) throw new Error('Abrir ou cancelar a confirmação solicitou a exclusão remota.');
    await click('#cloudflare-remote-tunnels-search button[type=submit]');
    await waitFor(`document.querySelector('${remoteTunnelsTable}').textContent.includes('Túnel gerenciado pelo daemon')
        && document.querySelector('${remoteDeleteButton}:enabled')`,
        'A consulta atual não preservou a ação para o túnel externo com estado desconhecido.');
    const manageRemoteTunnel = remoteTunnelsTable + ' a.catalog-icon-button[href="?section=cloudflare&tab=tuneis#cloudflare-tunnel-record-teste"]';
    if (!await evaluate(`(() => {
        const link = document.querySelector('${manageRemoteTunnel}');
        const menuIcon = document.querySelector('#cloudflare-tab-tuneis svg');
        return !!link && !!menuIcon && link.querySelector('svg')?.innerHTML === menuIcon.innerHTML
            && !link.textContent.trim() && !!link.getAttribute('aria-label') && !!link.title
            && !document.querySelector('#cloudflare-delete-remote-tunnel-34567890-abcd-4321-abcd-123456789abc:enabled')
            && !document.querySelector('#cloudflare-delete-remote-tunnel-23456789-abcd-4321-abcd-123456789abc:enabled');
    })()`)) throw new Error('O inventário deve mostrar o ícone de Túneis para o item vinculado e proteger a publicação integrada.');
    await click(remoteDeleteButton);
    if (await evaluate(`document.querySelector('${remoteDeleteSubmit}:enabled')?.checkVisibility()`)) {
        throw new Error('A confirmação anterior permaneceu acionável durante a nova consulta de segurança.');
    }
    await waitFor(remoteDeleteReady, 'A confirmação remota não reabriu com nova consulta de segurança.');
    await click(remoteDeleteSubmit);
    await waitFor(`!document.querySelector('${remoteDeleteDialog}[open]')
        && !document.querySelector('${remoteTunnelsTable}').textContent.includes('${inventoryId}')
        && document.querySelector('${remoteTunnelsTable}').textContent.includes('Publicação protegida')
        && ${recordsInclude('api-admin.tuneis.exemplo.test', 'CNAME')}
        && window.testPageInstance === 'portal'`, 'Excluir o túnel remoto não atualizou somente o item confirmado.');
    if (JSON.stringify(dnsSearches) !== JSON.stringify([
        ['zona-tuneis', 'api', '', '1', null], ['zona-tuneis', 'api', '', '2', null], ['zona-tuneis', 'api', 'CNAME', '1', null],
    ]) || JSON.stringify(remoteDeletePreparations) !== JSON.stringify([
        ['equipe-nova', connectedInventoryId, null, null], ['equipe-nova', connectedInventoryId, null, null],
        ['equipe-nova', connectedInventoryId, null, null], ['equipe-nova', inventoryId, null, null], ['equipe-nova', inventoryId, null, null],
    ]) || JSON.stringify(remoteConnectionCleanups) !== JSON.stringify([
        ['equipe-nova', connectedInventoryId, 'a'.repeat(32), '1'],
    ]) || JSON.stringify(remoteDeletions) !== JSON.stringify([['equipe-nova', inventoryId, 'f'.repeat(32), '1']])) {
        throw new Error('As buscas DNS ou a confirmação de exclusão não enviaram os parâmetros esperados.');
    }

    if (await evaluate(`document.querySelector('#cloudflare-tunnels')?.checkVisibility() || ${tunnelError}`)) {
        throw new Error('Consultas exibe o painel de gerenciamento ou os avisos de conector.');
    }
    const tunnelsPage = '#cloudflare-panel-tuneis:not([hidden])';
    const openTunnelsPage = async () => {
        await click('#cloudflare-tab-tuneis');
        await waitFor(`location.search === '?section=cloudflare&tab=tuneis' && document.querySelector('${tunnelsPage} #cloudflare-tunnels')`,
            'A aba Túneis não abriu o painel de gerenciamento.');
    };
    const dismissTunnelError = async () => {
        await waitFor(tunnelError, 'A página de Túneis não apresentou o aviso de conector.');
        await evaluate(`[...document.querySelectorAll('#portal-notifications [data-portal-notification=error] p')]
            .find(text => text.textContent.includes('O conector perdeu a conexão de teste.')).click()`);
        await waitFor('!' + tunnelError, 'O clique no texto do aviso do túnel não o dispensou.');
    };
    const openCloudflareAccounts = async () => {
        await evaluate(`(() => {
            const drawer = document.querySelector('#settings-drawer');
            if (drawer.inert) document.querySelector('[data-settings-toggle]').click();
            if (drawer.dataset.settingsView === 'main') drawer.querySelector('[data-settings-next]').click();
            drawer.querySelector('nav[data-drawer-view=settings] a[href="?section=cloudflare"]').click();
        })()`);
        await waitFor("document.querySelector('#portal-view[data-portal-view=cloudflare] #cloudflare-tab-contas')",
            'A navegação de volta para Cloudflare não carregou as abas.');
        await click('#cloudflare-tab-contas');
    };
    await click(manageRemoteTunnel);
    await waitFor(`location.search === '?section=cloudflare&tab=tuneis' && document.querySelector('${tunnelsPage} #cloudflare-tunnels')`,
        'O botão com o ícone de túnel não abriu a página de Túneis.');
    if (!await evaluate(`(() => {
        const tabs = [...document.querySelectorAll('.cloudflare-tablist [role=tab]')];
        const panel = document.querySelector('${tunnelsPage} #cloudflare-tunnels');
        return tabs.map(tab => tab.textContent.trim()).join('|') === 'Executável|Contas e Zonas|Túneis|Consultas'
            && !document.querySelector('#settings-drawer a[href="?section=tuneis"]')
            && panel?.querySelector('h2')?.textContent.trim() === 'Túneis'
            && panel.querySelector('.panel-header svg')?.innerHTML === tabs[2].querySelector('svg')?.innerHTML
            && !document.querySelector('${tunnelsPage} #cloudflare-remote-tunnels')
            && location.hash === '#cloudflare-tunnel-record-teste'
            && window.testPageInstance === 'portal';
    })()`)) throw new Error('A aba Túneis deve exibir só o painel de gerenciamento e receber o atalho do inventário.');
    await dismissTunnelError();
    await openCloudflareAccounts();

    await click('#cloudflare-include-account');
    await waitFor(`document.querySelector('${registrationDialog}[open]')`, 'O diálogo de inclusão não reabriu.');
    await evaluate(`window.registrationForm = document.querySelector('${registrationForm}');
        fillAccountField('alias', 'Equípe Validada');
        fillAccountField('credential_profile', 'equipe')`);
    await click(validateKeePass);
    await waitFor(`registrationForm.elements.credential_mode.value === 'provided'
        && !registrationForm.elements.account_id.disabled && !registrationForm.elements.api_token.disabled`,
        'A entrada vazia no KeePass não liberou os campos.');
    await evaluate(`fillAccountField('account_id', '4'.repeat(32)); fillAccountField('api_token', '${validToken}')`);
    await click(testAccess);
    await waitFor(hasNotification('success', 'A Cloudflare confirmou o acesso a esta conta.', dialogNotices), 'O teste separado não confirmou o acesso.');
    await click(saveAccount);
    await waitFor(`!document.querySelector('${registrationDialog}[open]') && document.querySelector('#cloudflare-account-record-equipe-validada')`,
        'Salvar a conta validada não fechou o diálogo e atualizou a lista.');
    await waitFor(hasNotification('success', 'Conta Cloudflare salva.'), 'Salvar a conta não confirmou o sucesso.');
    await checkCatalogTable('#cloudflare-account-record-equipe-validada', 'equipe-validada');
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 640, deviceScaleFactor: 1, mobile: false});
    await checkCatalogTable('#cloudflare-account-record-equipe-validada', 'equipe-validada');
    await command('Emulation.setDeviceMetricsOverride', {width: 1024, height: 560, deviceScaleFactor: 1, mobile: false});
    if (accountSaves.join(',') !== 'false,false,true,false' || !await evaluate(`window.testPageInstance === 'portal'
        && !document.documentElement.outerHTML.includes('${validToken}')
        && !document.documentElement.outerHTML.includes('${rejectedToken}')`)) {
        throw new Error('A sequência de salvamento ficou incorreta, houve uma recarga ou um token apareceu no HTML.');
    }

    await click('#cloudflare-include-account');
    await waitFor(`document.querySelector('${registrationDialog}[open]')`, 'O diálogo de inclusão não reabriu para reutilizar o KeePass.');
    await evaluate(`window.registrationForm = document.querySelector('${registrationForm}');
        fillAccountField('alias', 'Equipe do Cofre');
        fillAccountField('credential_profile', 'equipe')`);
    await click(validateKeePass);
    await waitFor(`document.querySelector('${vaultChoice}').checkVisibility()`, 'O KeePass não ofereceu reutilizar as credenciais existentes.');
    await click(keepCredentials);
    const usesVault = `registrationForm.elements.credential_mode.value === 'existing'
        && registrationForm.elements.account_id.disabled && registrationForm.elements.api_token.disabled
        && registrationForm.elements.account_id.value === '••••••••' && registrationForm.elements.api_token.value === '••••••••'
        && !document.querySelector('${testAccess}').disabled && !document.querySelector('${saveAccount}').disabled`;
    await waitFor(usesVault, 'Reutilizar não exibiu as máscaras com os campos desabilitados.');
    await evaluate(`fillAccountField('credential_profile', 'local'); fillAccountField('credential_profile', 'equipe')`);
    if (!await evaluate(`registrationForm.elements.keepass_ticket.disabled && registrationForm.elements.account_id.value === ''
        && registrationForm.elements.api_token.value === '' && document.querySelector('${testAccess}').disabled`)) {
        throw new Error('Alterar o perfil deveria descartar a validação anterior.');
    }
    await click(validateKeePass);
    await waitFor(`document.querySelector('${vaultChoice}').checkVisibility()`, 'A revalidação do perfil não concluiu.');
    await click(keepCredentials);
    await waitFor(usesVault, 'Reutilizar após revalidar não habilitou Testar acesso.');
    await click(testAccess);
    await waitFor(hasNotification('success', 'A Cloudflare confirmou o acesso a esta conta.', dialogNotices), 'Testar acesso com o KeePass falhou.');
    await click(saveAccount);
    await waitFor(`!document.querySelector('${registrationDialog}[open]') && document.querySelector('#cloudflare-account-record-equipe-do-cofre')`,
        'Salvar a conta com o KeePass não atualizou a lista.');
    const existingRequests = keepassRequests.filter(([, mode]) => mode === 'existing');
    if (existingRequests.length !== 2 || existingRequests.some(([, , hasId, hasToken]) => hasId || hasToken)
        || keepassRequests.filter(([action]) => action === 'cloudflare:validate_account_keepass')
            .some(([, mode, hasId, hasToken]) => mode || hasId || hasToken)) {
        throw new Error('Validar ou usar o KeePass enviou valores de credencial ao servidor.');
    }

    const savedAccess = 'A Cloudflare confirmou o acesso a esta conta.';
    const editTrigger = '#cloudflare-edit-account-equipe-validada';
    const editDialog = '#cloudflare-edit-account-dialog-equipe-validada';
    const editForm = '#cloudflare-edit-account-form-equipe-validada';
    const editNotices = editDialog + '[open] [data-portal-notifications]';
    const editCancel = editDialog + ' [data-portal-close-dialog]';
    const editTest = editDialog + ' button[value="cloudflare:test_saved_account"]';
    const editSave = editDialog + ' button[value="cloudflare:save_account"]';
    await click('#cloudflare-test-account-equipe-validada');
    await waitFor(hasNotification('success', savedAccess), 'Testar na linha não confirmou o acesso à conta salva.');

    await click(editTrigger);
    await waitFor(`document.querySelector('${editDialog}[open]')`, 'Editar na linha não abriu o diálogo.');
    await evaluate(`window.editAccountForm = document.querySelector('${editForm}');
        window.setEditedEntry = value => {
            const field = editAccountForm.elements.credential_entry_path;
            field.value = value;
            field.dispatchEvent(new Event('input', {bubbles: true}));
        };
        setEditedEntry('Equipe/Cloudflare:Rascunho')`);
    await click(editCancel);
    await waitFor(`!document.querySelector('${editDialog}[open]') && document.activeElement.id === '${editTrigger.slice(1)}'`,
        'Cancelar a edição não devolveu o foco ao ícone.');
    await click(editTrigger);
    if (!await evaluate(`editAccountForm.elements.credential_entry_path.value === 'Shikigami/Serviço/Cloudflare:Conta:equipe-validada'`)) {
        throw new Error('Reabrir a edição preservou o rascunho que foi cancelado.');
    }
    await evaluate(`editAccountForm.elements.credential_profile.value = 'local'; setEditedEntry('Equipe/Cloudflare:Indisponível')`);
    await click(editSave);
    await waitFor(hasNotification('error', 'Entrada de teste indisponível.', editNotices), 'Salvar com erro fechou o diálogo ou deixou de informar a falha.');
    if (!await evaluate(`editAccountForm.isConnected && editAccountForm.elements.credential_entry_path.value === 'Equipe/Cloudflare:Indisponível'`)) {
        throw new Error('A falha de salvamento descartou o rascunho de edição.');
    }
    await evaluate(`setEditedEntry('Equipe/Cloudflare:Atualizada')`);
    await click(editTest);
    await waitFor(hasNotification('success', savedAccess, editNotices), 'Testar na edição não mostrou o acesso dentro do diálogo.');
    if (!await evaluate(`editAccountForm.isConnected && editAccountForm.elements.credential_entry_path.value === 'Equipe/Cloudflare:Atualizada'`)) {
        throw new Error('O teste de acesso desmontou os campos em edição.');
    }
    await click(editSave);
    await waitFor(`!document.querySelector('${editDialog}[open]') && document.activeElement.id === '${editTrigger.slice(1)}'
        && document.querySelector('${editForm}').elements.credential_entry_path.value === 'Equipe/Cloudflare:Atualizada'`,
        'Salvar não atualizou o cadastro nem voltou o foco ao ícone Editar.');

    const deleteDialog = alias => '#cloudflare-delete-account-dialog-' + alias;
    const deleteButton = alias => deleteDialog(alias) + ' button[type=submit]:not([data-portal-close-dialog])';
    const deleteKeePass = alias => '#cloudflare-delete-account-keepass-' + alias;
    const openDelete = async alias => {
        await click('#cloudflare-delete-account-' + alias);
        await waitFor(`document.querySelector('${deleteDialog(alias)}[open]')`, 'O ícone Excluir não abriu a confirmação.');
        if (await evaluate(`document.querySelector('${deleteKeePass(alias)}').checked`)) {
            throw new Error('A exclusão da entrada KeePass não deve começar selecionada.');
        }
    };
    await openDelete('equipe-do-cofre');
    await click(deleteKeePass('equipe-do-cofre'));
    await click(deleteDialog('equipe-do-cofre') + ' [data-portal-close-dialog]');
    await waitFor(`!document.querySelector('${deleteDialog('equipe-do-cofre')}[open]')
        && document.activeElement.id === 'cloudflare-delete-account-equipe-do-cofre'`, 'Cancelar a exclusão não devolveu o foco à linha.');
    if (accountActions.some(([action]) => action === 'cloudflare:delete_account')) {
        throw new Error('Cancelar a exclusão enviou uma solicitação ao servidor.');
    }

    await openDelete('equipe-nova');
    await click(deleteButton('equipe-nova'));
    await waitFor(hasNotification('error', 'A conta de teste está em uso.', deleteDialog('equipe-nova') + '[open] [data-portal-notifications]'),
        'O bloqueio da exclusão não manteve o erro na confirmação.');
    await click(deleteDialog('equipe-nova') + ' [data-portal-close-dialog]');

    await openDelete('equipe-do-cofre');
    await click(deleteButton('equipe-do-cofre'));
    await waitFor(`!document.querySelector('#cloudflare-account-record-equipe-do-cofre')
        && document.activeElement.id === 'cloudflare-include-account'`, 'Excluir a conta não atualizou a lista e o foco.');

    await openDelete('equipe-validada');
    await click(deleteKeePass('equipe-validada'));
    await click(deleteButton('equipe-validada'));
    await waitFor(`!document.querySelector('#cloudflare-account-record-equipe-validada') && window.testPageInstance === 'portal'`,
        'Excluir a conta e a entrada KeePass recarregou o portal ou não atualizou a lista.');
    if (JSON.stringify(accountActions) !== JSON.stringify([
        ['cloudflare:test_saved_account', 'equipe-validada', null, null],
        ['cloudflare:test_saved_account', 'equipe-validada', null, 'Equipe/Cloudflare:Atualizada'],
        ['cloudflare:delete_account', 'equipe-nova', null, null],
        ['cloudflare:delete_account', 'equipe-do-cofre', null, null],
        ['cloudflare:delete_account', 'equipe-validada', '1', null],
    ])) throw new Error('As ações da conta não transmitiram as referências e as confirmações esperadas.');

    const newZone = '#cloudflare-zone-new';
    const newZoneDialog = '#cloudflare-include-zone-dialog';
    const editZone = '#cloudflare-zone-edit-zona-exemplo-test';
    const editZoneDialog = '#cloudflare-edit-zone-dialog-zona-exemplo-test';
    const customizeZonePath = ' [data-cloudflare-customize-entry-path]';
    const specificZoneToken = ' [data-cloudflare-zone-specific-token]';
    const zoneCredentialFields = '[data-cloudflare-zone-credential-fields]';
    const zonePath = 'Shikigami/Serviço/Cloudflare:Zona:zona.exemplo.test';
    const customZonePath = '/Equipe/Cloudflare:Zona customizada';
    const zonesTestResult = 'A Cloudflare confirmou a zona na conta e a leitura dos registros DNS.';
    const accountZoneTestResult = 'Zona e leitura de DNS confirmadas com o token da conta.';
    const zoneTestButton = dialog => dialog + ' button[value="cloudflare:test_zone_credentials"]';
    const zoneSaveButton = dialog => dialog + ' button[value="cloudflare:save_zone"]';
    const fillZone = (selector, values) => evaluate(`(() => {
        const form = document.querySelector(${JSON.stringify(selector)});
        for (const [name, value] of Object.entries(${JSON.stringify(values)})) {
            const field = form.elements.namedItem(name);
            field.value = value;
            field.dispatchEvent(new Event('input', {bubbles: true}));
        }
    })()`);
    const usesAccountSource = selector => `(() => {
        const form = document.querySelector(${JSON.stringify(selector)});
        const data = new FormData(form);
        const fields = form.querySelector('${zoneCredentialFields}');
        return !form.querySelector('${specificZoneToken.trim()}').checked && fields.hidden && fields.disabled
            && data.get('credential_source') === 'account'
            && ['credential_profile', 'credential_entry_path', 'credential_path_mode'].every(key => !data.has(key));
    })()`;
    const zoneDialogFits = selector => `(() => {
        const dialog = document.querySelector(${JSON.stringify(selector)});
        const box = dialog.getBoundingClientRect();
        return box.left >= -1 && box.right <= innerWidth + 1
            && [...dialog.querySelectorAll('footer button')].every(button => {
                const edge = button.getBoundingClientRect();
                return edge.width > 0 && edge.left >= box.left - 1 && edge.right <= box.right + 1;
            });
    })()`;
    await command('Emulation.setDeviceMetricsOverride', {width: 360, height: 700, deviceScaleFactor: 1, mobile: true});
    await click('#cloudflare-include-zone');
    await waitFor(`document.querySelector('${newZoneDialog}[open]')`, 'Incluir zona não abriu o diálogo.');
    if (!await evaluate(`document.querySelector('${newZone} input:not([type=hidden])').name === 'domain'
        && !document.querySelector('${newZone}').elements.namedItem('alias')
        && ${usesAccountSource(newZone)} && ${zoneDialogFits(newZoneDialog)}`)) {
        throw new Error('Incluir zona no celular deve começar pelo domínio e usar apenas a credencial da conta por padrão.');
    }
    await click(newZone + specificZoneToken);
    await fillZone(newZone, { domain: 'Rascunho.Exemplo.Test.' });
    await waitFor(`!document.querySelector('${newZone} ${zoneCredentialFields}').hidden
        && !document.querySelector('${newZone} ${zoneCredentialFields}').disabled
        && document.querySelector('${newZone}').elements.credential_entry_path.value === 'Shikigami/Serviço/Cloudflare:Zona:rascunho.exemplo.test'
        && ${zoneDialogFits(newZoneDialog)}`, 'O token específico no celular não habilitou a sugestão de entrada ao digitar.');
    await click(newZone + customizeZonePath);
    const initialZoneRevision = await evaluate(`document.querySelector('${newZone}').elements.revision.value`);
    const refreshedZoneRevision = String(Number(initialZoneRevision) + 1);
    await fillZone(newZone, { credential_entry_path: '/Equipe/Rascunho descartado', revision: refreshedZoneRevision });
    await click(newZoneDialog + ' [data-portal-close-dialog]');
    await waitFor(`!document.querySelector('${newZoneDialog}[open]') && document.querySelector('${newZone}').elements.domain.value === ''`,
        'Cancelar não fechou a inclusão e limpou o rascunho da zona.');
    await click('#cloudflare-include-zone');
    await waitFor(`document.querySelector('${newZoneDialog}[open]') && (() => {
        const form = document.querySelector('${newZone}');
        return form.elements.domain.value === '' && form.elements.credential_entry_path.disabled
            && form.elements.credential_entry_path.value === 'Shikigami/Serviço/Cloudflare:Zona:{domain}'
            && form.elements.revision.value === '${refreshedZoneRevision}' && ${usesAccountSource(newZone)};
    })()`, 'Reabrir a inclusão deve limpar o rascunho com a revisão atual do catálogo.');
    await fillZone(newZone, { domain: 'ZONA.Exemplo.Test.', account: 'equipe-nova',
        zone_id: '6'.repeat(32), revision: initialZoneRevision });
    const usesZoneDefault = selector => `(() => {
        const form = document.querySelector(${JSON.stringify(selector)});
        return form.elements.credential_entry_path.disabled
            && form.elements.credential_entry_path.value === '${zonePath}'
            && form.elements.credential_source.value === 'zone'
            && form.elements.credential_path_mode.value === 'standard'
            && !form.querySelector('${customizeZonePath.trim()}').checked
            && !new FormData(form).has('credential_entry_path')
            && new FormData(form).get('credential_profile') === 'local';
    })()`;
    await evaluate(`window.draftZoneForm = document.querySelector('${newZone}')`);
    await click(zoneTestButton(newZoneDialog));
    await waitFor(hasNotification('success', accountZoneTestResult, newZoneDialog + '[open] [data-portal-notifications]'),
        'Testar a zona antes de salvar não usou a conta selecionada.');
    if (!await evaluate(`window.draftZoneForm.isConnected && window.draftZoneForm.elements.domain.value === 'ZONA.Exemplo.Test.'
        && ${usesAccountSource(newZone)}`)) throw new Error('Testar com a conta descartou o domínio ou mudou a origem.');

    await click(newZone + specificZoneToken);
    await fillZone(newZone, { credential_profile: 'local' });
    if (!await evaluate(usesZoneDefault(newZone))) throw new Error('Ativar token específico não mostrou a entrada padrão por domínio.');
    await click(newZone + customizeZonePath);
    await fillZone(newZone, { credential_entry_path: customZonePath });
    await click(newZone + customizeZonePath);
    if (!await evaluate(usesZoneDefault(newZone))) throw new Error('Desativar Personalizar entrada não restaurou o padrão da zona.');
    await click(newZone + customizeZonePath);
    if (!await evaluate(`document.querySelector('${newZone}').elements.credential_entry_path.value === '${customZonePath}'`)) {
        throw new Error('Alternar Personalizar entrada descartou o rascunho do caminho.');
    }
    await click(newZone + customizeZonePath);
    await click(zoneTestButton(newZoneDialog));
    await waitFor(hasNotification('success', zonesTestResult, newZoneDialog + '[open] [data-portal-notifications]'),
        'Testar a inclusão com token específico não confirmou o acesso dentro do diálogo.');
    if (!await evaluate(`window.draftZoneForm.isConnected && window.draftZoneForm.elements.domain.value === 'ZONA.Exemplo.Test.'
        && ${usesZoneDefault(newZone)}`)) throw new Error('Testar a zona substituiu o rascunho.');
    await click(newZone + specificZoneToken);
    await click(zoneSaveButton(newZoneDialog));
    await waitFor(`!document.querySelector('${newZoneDialog}[open]') && document.querySelector('${editZone}') && ${usesAccountSource(editZone)}
        && document.activeElement.id === 'cloudflare-include-zone'`, 'Salvar a zona não atualizou a lista e devolveu o foco.');

    const zoneRow = '#cloudflare-zone-record-zona-exemplo-test';
    await checkCatalogTable(zoneRow, 'zona.exemplo.test');
    await checkCatalogTable(unverifiedAccount, 'equipe-nova');
    await openDelete('equipe-nova');
    await click(deleteButton('equipe-nova'));
    await waitFor(hasNotification('error', 'A conta de teste está em uso.', deleteDialog('equipe-nova') + '[open] [data-portal-notifications]'),
        'A exclusão da conta vinculada deveria mostrar o erro na confirmação.');
    await click(deleteDialog('equipe-nova') + ' [data-portal-close-dialog]');
    await waitFor(`!document.querySelector('${deleteDialog('equipe-nova')}[open]') && document.querySelector('${unverifiedAccount}')
        && document.querySelector('${zoneRow}') && document.activeElement.id === 'cloudflare-delete-account-equipe-nova'`,
        'A conta e a zona vinculada precisam permanecer na tabela após a recusa da exclusão.');
    await click('#cloudflare-test-zone-zona-exemplo-test');
    await waitFor(hasNotification('success', accountZoneTestResult), 'Testar a zona na lista não confirmou a leitura do DNS com a conta da zona salva.');

    await command('Emulation.setDeviceMetricsOverride', {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
    await checkCatalogTable(zoneRow, 'zona.exemplo.test');
    await click('#cloudflare-edit-zone-zona-exemplo-test');
    await waitFor(`document.querySelector('${editZoneDialog}[open]') && ${usesAccountSource(editZone)} && ${zoneDialogFits(editZoneDialog)}`,
        'Editar zona no desktop não conservou o token da conta como origem salva.');
    await evaluate(`window.savedZoneForm = document.querySelector('${editZone}')`);
    await click(editZone + specificZoneToken);
    await fillZone(editZone, { credential_profile: 'local' });
    await click(editZone + customizeZonePath);
    await fillZone(editZone, { credential_entry_path: '/Equipe/Cloudflare:Acesso negado' });
    await click(zoneSaveButton(editZoneDialog));
    await waitFor(hasNotification('error', 'Acesso de teste à zona negado.', editZoneDialog + '[open] [data-portal-notifications]'),
        'O erro ao salvar não ficou no diálogo de edição.');
    if (!await evaluate(`window.savedZoneForm.isConnected && window.savedZoneForm.elements.credential_entry_path.value === '/Equipe/Cloudflare:Acesso negado'`)) {
        throw new Error('A falha ao salvar descartou a entrada em edição.');
    }
    const missingZoneEntry = '/Equipe/Cloudflare:Entrada ausente';
    await fillZone(editZone, { credential_entry_path: missingZoneEntry });
    await click(zoneTestButton(editZoneDialog));
    const zoneNotices = editZoneDialog + '[open] [data-portal-notifications]';
    await waitFor(`${hasNotification('error', 'A entrada KeePass da zona não foi encontrada.', zoneNotices)}
        && ${hasNotification('error', 'no campo Senha', zoneNotices)} && ${hasNotification('error', 'Personalizar entrada', zoneNotices)}`,
        'Testar uma entrada KeePass ausente não explicou como corrigi-la.');
    if (!await evaluate(`window.savedZoneForm.isConnected && window.savedZoneForm.elements.credential_entry_path.value === '${missingZoneEntry}'`)) {
        throw new Error('O erro do KeePass descartou o rascunho da zona.');
    }
    await fillZone(editZone, { credential_entry_path: customZonePath });
    await click(zoneTestButton(editZoneDialog));
    await waitFor(hasNotification('success', zonesTestResult, editZoneDialog + '[open] [data-portal-notifications]'),
        'Testar os valores da edição de zona não confirmou o acesso.');
    if (!await evaluate(`window.savedZoneForm.isConnected && window.savedZoneForm.elements.credential_entry_path.value === '${customZonePath}'`)) {
        throw new Error('Testar a edição de zona descartou o caminho personalizado.');
    }
    await click(zoneSaveButton(editZoneDialog));
    await waitFor(`!document.querySelector('${editZoneDialog}[open]') && !window.savedZoneForm.isConnected && (() => {
        const form = document.querySelector('${editZone}');
        return form.elements.alias.value === 'zona-exemplo-test' && form.elements.credential_source.value === 'zone'
            && form.elements.credential_path_mode.value === 'custom' && !form.querySelector('${zoneCredentialFields}').hidden
            && !form.elements.credential_entry_path.disabled && form.elements.credential_entry_path.value === '${customZonePath}'
            && form.querySelector('${customizeZonePath.trim()}').checked && window.testPageInstance === 'portal'
            && document.activeElement.id === 'cloudflare-edit-zone-zona-exemplo-test';
    })()`, 'Editar uma zona perdeu o alias ou o caminho personalizado após o salvamento AJAX.');

    const usesSavedSpecificToken = `(() => {
        const form = document.querySelector('${editZone}');
        return form.elements.credential_source.value === 'zone' && form.elements.credential_profile.value === 'local'
            && form.elements.credential_path_mode.value === 'custom' && form.elements.credential_entry_path.value === '${customZonePath}'
            && form.querySelector('${specificZoneToken.trim()}').checked && !form.querySelector('${zoneCredentialFields}').disabled;
    })()`;
    await click('#cloudflare-test-zone-zona-exemplo-test');
    await waitFor(hasNotification('success', zonesTestResult), 'Testar na lista não usou o token específico salvo.');
    await click('#cloudflare-edit-zone-zona-exemplo-test');
    await waitFor(`document.querySelector('${editZoneDialog}[open]') && ${usesSavedSpecificToken} && ${zoneDialogFits(editZoneDialog)}`,
        'A zona não reabriu no desktop com a entrada específica salva.');
    await click(editZone + specificZoneToken);
    if (!await evaluate(usesAccountSource(editZone))) throw new Error('Voltar para o token da conta ainda enviaria os controles específicos.');
    await click(editZoneDialog + ' [data-portal-close-dialog]');
    await waitFor(`!document.querySelector('${editZoneDialog}[open]')`, 'Cancelar não fechou a edição da fonte do token.');
    await click('#cloudflare-edit-zone-zona-exemplo-test');
    await waitFor(`document.querySelector('${editZoneDialog}[open]') && ${usesSavedSpecificToken}`,
        'Cancelar a edição não recuperou o token específico que estava salvo.');
    await click(editZone + specificZoneToken);
    await click(zoneTestButton(editZoneDialog));
    await waitFor(hasNotification('success', accountZoneTestResult, zoneNotices), 'Não foi possível testar a troca para o token da conta.');
    await click(zoneSaveButton(editZoneDialog));
    await waitFor(`!document.querySelector('${editZoneDialog}[open]') && ${usesAccountSource(editZone)}`,
        'Salvar zona não manteve o token da conta como fonte após a edição.');
    const accountRequests = zoneCredentialActions.filter(([, source]) => source === 'account');
    const specificRequests = zoneCredentialActions.filter(([, , , , path]) => path === customZonePath);
    if (accountRequests.length !== 4 || accountRequests.some(([, , profile, mode, path]) => profile || mode || path)
        || JSON.stringify(specificRequests) !== JSON.stringify([
            ['cloudflare:test_zone_credentials', 'zone', 'local', 'custom', customZonePath],
            ['cloudflare:save_zone', 'zone', 'local', 'custom', customZonePath],
        ])) throw new Error('Testar e salvar devem transmitir a fonte atual e somente os dados ativos da credencial.');

    const deleteZoneTrigger = '#cloudflare-delete-zone-zona-exemplo-test';
    const deleteZoneDialog = '#cloudflare-delete-zone-dialog-zona-exemplo-test';
    const deleteZoneForm = '#cloudflare-delete-zone-form-zona-exemplo-test';
    if (!await evaluate(`(() => {
        const button = document.querySelector('${deleteZoneTrigger}');
        const actions = document.querySelector('${zoneRow} td');
        return actions.contains(button) && [...actions.querySelectorAll('button')].at(-1) === button
            && button.getAttribute('aria-label').includes('Excluir') && !!button.querySelector('svg');
    })()`)) throw new Error('A lixeira da zona não ficou junto aos ícones de editar e testar.');
    await click(deleteZoneTrigger);
    await waitFor(`document.querySelector('${deleteZoneDialog}[open]')?.textContent.includes('zona.exemplo.test')`,
        'Excluir a zona não abriu uma confirmação com o domínio selecionado.');
    await click(deleteZoneDialog + ' [data-portal-close-dialog]');
    await waitFor(`!document.querySelector('${deleteZoneDialog}[open]') && document.activeElement.id === '${deleteZoneTrigger.slice(1)}'
        && document.querySelector('${zoneRow}')`, 'Cancelar a exclusão da zona não manteve a linha e o foco.');
    if (zoneDeletions.length) throw new Error('Cancelar a exclusão da zona enviou uma alteração.');

    await click(deleteZoneTrigger);
    const zoneRevision = await evaluate(`document.querySelector('${deleteZoneForm}').elements.revision.value`);
    await click(deleteZoneDialog + ' button[type=submit]');
    await waitFor(`!document.querySelector('${deleteZoneDialog}[open]') && !document.querySelector('${zoneRow}')
        && document.activeElement.id === 'cloudflare-include-zone' && window.testPageInstance === 'portal'`,
        'Confirmar a exclusão da zona não atualizou o painel por AJAX e devolveu o foco.');
    if (JSON.stringify(zoneDeletions) !== JSON.stringify([['zona-exemplo-test', zoneRevision, '1']])) {
        throw new Error('A exclusão da zona não enviou a revisão e a confirmação esperadas.');
    }

    await openTunnelsPage();
    await openCloudflareAccounts();
    await click('#cloudflare-edit-account-equipe-nova');
    await waitFor(`document.querySelector('#cloudflare-edit-account-dialog-equipe-nova[open]')`, 'A conta que permaneceu não abriu para edição.');
    await evaluate('history.go(-2)');
    await waitFor(`location.search === '?section=cloudflare&tab=tuneis'
        && document.querySelector('${tunnelsPage} #cloudflare-tunnels')
        && !document.querySelector('#cloudflare-edit-account-dialog-equipe-nova[open]')`,
        'Voltar pelo histórico não restaurou Túneis ou deixou aberto um diálogo de Contas.');
    await dismissTunnelError();
    const legacyTunnelDialog = '#cloudflare-manage-tunnel-dialog-teste';
    await click('#cloudflare-manage-tunnel-teste');
    await waitFor(`document.querySelector('${legacyTunnelDialog}[open] form [name=action][value="cloudflare:save_tunnel"]')`,
        'A ação da linha legada deixou de abrir a administração do túnel.');
    await click(legacyTunnelDialog + ' [data-portal-close-dialog]');

    const tunnelDialog = '#cloudflare-include-tunnel-dialog';
    const newTunnel = '#cloudflare-tunnel-new';
    const tunnelPreview = '[data-cloudflare-tunnel-hostname-preview]';
    const tunnelTable = '#cloudflare-tunnels .catalog-table-frame > table.catalog-table[aria-labelledby="cloudflare-tunnels-title"]';
    const checkTunnelTable = async () => {
        const layout = await evaluate(`(() => {
            const table = document.querySelector(${JSON.stringify(tunnelTable)});
            const panel = table?.closest('#cloudflare-tunnels.catalog-panel');
            if (!panel) return { sharedTable: false };
            const header = panel.querySelector(':scope > .panel-header');
            const footer = panel.querySelector(':scope > footer.catalog-footer');
            const include = footer?.querySelector('button#cloudflare-include-tunnel');
            if (!header || !include) return { panelStructure: false };
            const panelBox = panel.getBoundingClientRect();
            const tableBox = table.getBoundingClientRect();
            const frame = table.parentElement;
            const footerStyle = getComputedStyle(footer);
            const buttonRight = include.getBoundingClientRect().right;
            const footerContentRight = footer.getBoundingClientRect().right - parseFloat(footerStyle.paddingRight);
            return {
                insidePanel: tableBox.left >= panelBox.left && tableBox.right <= panelBox.right
                    && panelBox.right <= innerWidth + 1 && frame.scrollWidth <= frame.clientWidth + 1,
                standardRows: [...table.tBodies[0].rows].every(row => row.cells[0].matches('th[scope=row]') && row.cells.length === 3)
                    && [...table.tHead.rows[0].cells].map(cell => cell.textContent.trim()).join(',') === 'Hostname,Status,Ações',
                separators: getComputedStyle(header).borderBottomWidth === '2px'
                    && footerStyle.borderTopWidth === '0px',
                footer: Math.abs(buttonRight - footerContentRight) <= 2,
                noChevrons: header.querySelectorAll('svg').length === 1 && !panel.querySelector('summary'),
                noMiniApps: !panel.textContent.includes('Mini Apps') && !panel.querySelector('a[href*="mini-apps"]'),
            };
        })()`);
        if (Object.values(layout).some(valid => !valid)) {
            throw new Error('O painel de túneis não seguiu a tabela compartilhada: ' + JSON.stringify(layout));
        }
    };
    const openTunnelDialog = async () => {
        await click('#cloudflare-include-tunnel');
        await waitFor(`document.querySelector('${tunnelDialog}[open]') && ${zoneDialogFits(tunnelDialog)}`,
            'O cadastro de túnel não abriu com os controles visíveis no diálogo.');
    };
    const fillTunnel = (values, selector = newTunnel) => evaluate(`(() => {
        const form = document.querySelector('${selector}');
        for (const [name, value] of Object.entries(${JSON.stringify(values)})) {
            if (name === 'destination_type') {
                const option = [...form.querySelectorAll('[name="destination_type"]')].find(radio => radio.value === value);
                option.click();
                continue;
            }
            const field = form.elements.namedItem(name);
            field.value = value;
            field.dispatchEvent(new Event(field instanceof HTMLSelectElement ? 'change' : 'input', {bubbles:true}));
        }
    })()`);
    const tunnelDns = (hostname) => `(() => {
        const preview = document.querySelector('${newTunnel} ${tunnelPreview}');
        return preview.disabled && preview.value === ${JSON.stringify(hostname)};
    })()`;
    const tunnelDestination = (mode) => `(() => {
        const form = document.querySelector('${newTunnel}');
        const url = form.elements.destination_url;
        const forwards = ${mode === 'forward'};
        return form.elements.destination_type.value === '${mode}' && url.disabled === !forwards && url.required === forwards
            && url.closest('[data-cloudflare-tunnel-destination-url]').hidden === !forwards
            && new FormData(form).has('destination_url') === forwards;
    })()`;
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 700, deviceScaleFactor: 1, mobile: true});
    await openTunnelDialog();
    if (!await evaluate(`${tunnelDns('')} && ${tunnelDestination('instance')}`)) {
        throw new Error('O cadastro de túnel deve começar sem DNS e com destino na instância.');
    }
    const destinationLabels = await evaluate(`[...document.querySelectorAll('${newTunnel} input[name=destination_type]')]
        .map(option => option.labels[0]?.textContent.trim())`);
    if (JSON.stringify(destinationLabels) !== JSON.stringify(['Apontar para a interface web de Instância de teste', 'Túnel de redirecionamento'])) {
        throw new Error('O seletor de tipo não exibiu os rótulos esperados: ' + JSON.stringify(destinationLabels));
    }
    if (!await evaluate(`[...document.querySelectorAll('${newTunnel} input[name=destination_type]')]
        .every(option => option.labels[0].scrollWidth <= option.labels[0].clientWidth + 1)`)) {
        throw new Error('Os rótulos de destino ultrapassaram a largura do formulário no celular.');
    }
    await fillTunnel({ zone: 'zona-tuneis', hostname_label: 'painel' });
    await waitFor(tunnelDns('painel.tuneis.exemplo.test'), 'Digitar o host não compôs o DNS completo.');
    await fillTunnel({ zone: 'zona-hospedagem', destination_type: 'forward' });
    await waitFor(`${tunnelDns('painel.hospedagem.exemplo.test')} && ${tunnelDestination('forward')}`,
        'Trocar a zona ou selecionar redirecionamento não atualizou os campos derivados.');
    const saveTunnel = tunnelDialog + ' button[type=submit]';
    await click(saveTunnel);
    if (tunnelRegistrations.length || await evaluate(`document.querySelector('${newTunnel}').elements.destination_url.validity.valid`)) {
        throw new Error('O redirecionamento aceitou o cadastro sem URL de destino.');
    }
    const externalOrigin = 'http://origem.exemplo.test:8080';
    await fillTunnel({ destination_url: externalOrigin });
    await click(tunnelDialog + ' [data-portal-close-dialog]');
    await waitFor(`!document.querySelector('${tunnelDialog}[open]') && document.activeElement.id === 'cloudflare-include-tunnel'`,
        'Cancelar o cadastro de túnel não fechou o diálogo e devolveu o foco.');
    await openTunnelDialog();
    if (tunnelRegistrations.length !== 0 || !await evaluate(`
        !document.querySelector('${newTunnel}').elements.hostname_label.value
        && !document.querySelector('${newTunnel}').elements.destination_url.value
        && ${tunnelDns('')} && ${tunnelDestination('instance')}`)) {
        throw new Error('Cancelar enviou a operação ou manteve o rascunho do túnel.');
    }

    await fillTunnel({ hostname_label: 'painel', zone: 'zona-hospedagem', destination_type: 'forward', destination_url: externalOrigin });
    const startingRevision = await evaluate(`window.tunnelDraft = document.querySelector('${newTunnel}'); tunnelDraft.elements.revision.value`);
    await click(saveTunnel);
    await waitFor(hasNotification('error', 'O catálogo mudou durante o cadastro.', tunnelDialog + '[open] [data-portal-notifications]'),
        'O conflito de revisão do túnel não foi informado no diálogo.');
    const retryRevision = String(Number(startingRevision) + 1);
    if (!await evaluate(`tunnelDraft.isConnected && tunnelDraft.elements.revision.value === '${retryRevision}'
        && tunnelDraft.elements.hostname_label.value === 'painel' && tunnelDraft.elements.zone.value === 'zona-hospedagem'
        && tunnelDraft.elements.destination_url.value === '${externalOrigin}'
        && ${tunnelDns('painel.hospedagem.exemplo.test')} && ${tunnelDestination('forward')}`)) {
        throw new Error('A tentativa com erro recriou o formulário ou descartou o destino informado.');
    }
    await click(saveTunnel);
    const forwardRow = '#cloudflare-tunnel-record-painel-hospedagem-exemplo-test';
    await waitFor(`!document.querySelector('${tunnelDialog}[open]') && document.activeElement.id === 'cloudflare-include-tunnel'
        && document.querySelector('${forwardRow} th')?.textContent.includes('painel.hospedagem.exemplo.test')
        && document.querySelector('${forwardRow}')?.textContent.includes('${externalOrigin}')
        && document.querySelector('${forwardRow}')?.textContent.includes('Aguardando validação')
        && window.testPageInstance === 'portal'`, 'Salvar o túnel não fechou o diálogo nem atualizou a tabela via AJAX.');
    await waitFor(hasNotification('success', 'Túnel cadastrado.'), 'O cadastro não notificou o sucesso.');
    await checkTunnelTable();
    await command('Emulation.setDeviceMetricsOverride', {width: 1280, height: 800, deviceScaleFactor: 1, mobile: false});
    await openTunnelDialog();
    await fillTunnel({ hostname_label: 'Host-App', zone: 'zona-tuneis', destination_type: 'forward', destination_url: externalOrigin });
    await fillTunnel({ destination_type: 'instance' });
    const instanceHostname = 'host-app.tuneis.exemplo.test';
    if (!await evaluate(`${tunnelDns(instanceHostname)} && ${tunnelDestination('instance')}`)) {
        throw new Error('Selecionar a instância não ocultou e desativou a URL preenchida.');
    }
    const instanceRevision = await evaluate(`document.querySelector('${newTunnel}').elements.revision.value`);
    await click(saveTunnel);
    const instanceRow = '#cloudflare-tunnel-record-host-app-tuneis-exemplo-test';
    await waitFor(`!document.querySelector('${tunnelDialog}[open]') && window.testPageInstance === 'portal'
        && document.querySelector('${instanceRow}')?.textContent.includes('${instanceHostname}')`,
        'Salvar um túnel para a instância não atualizou a tabela via AJAX.');
    await checkTunnelTable();

    await openTunnelDialog();
    await fillTunnel({ hostname_label: 'host-app', zone: 'zona-tuneis', destination_type: 'forward', destination_url: externalOrigin });
    const duplicateRevision = await evaluate(`window.duplicateTunnelDraft = document.querySelector('${newTunnel}'); duplicateTunnelDraft.elements.revision.value`);
    await click(saveTunnel);
    await waitFor(hasNotification('error', 'O hostname já está vinculado a outro cadastro de túnel Cloudflare.',
        tunnelDialog + '[open] [data-portal-notifications]'), 'O hostname duplicado não apresentou o motivo no diálogo.');
    if (!await evaluate(`window.testPageInstance === 'portal' && duplicateTunnelDraft.isConnected
        && duplicateTunnelDraft.elements.revision.value === '${duplicateRevision}'
        && duplicateTunnelDraft.elements.hostname_label.value === 'host-app'
        && duplicateTunnelDraft.elements.zone.value === 'zona-tuneis'
        && duplicateTunnelDraft.elements.destination_url.value === '${externalOrigin}'
        && ${tunnelDns(instanceHostname)} && ${tunnelDestination('forward')}
        && document.querySelectorAll('${instanceRow}').length === 1
        && document.querySelector('${instanceRow}').textContent.includes('Instância de teste')`)) {
        throw new Error('Recusar o hostname duplicado alterou o cadastro ou descartou os dados do formulário.');
    }
    await click(tunnelDialog + ' [data-portal-close-dialog]');
    if (JSON.stringify(tunnelRegistrations) !== JSON.stringify([
        [startingRevision, '1', 'painel', 'zona-hospedagem', 'forward', externalOrigin],
        [retryRevision, '1', 'painel', 'zona-hospedagem', 'forward', externalOrigin],
        [instanceRevision, '1', 'Host-App', 'zona-tuneis', 'instance', null],
        [duplicateRevision, '1', 'host-app', 'zona-tuneis', 'forward', externalOrigin],
    ])) throw new Error('O formulário enviou campos incompatíveis com as opções de túnel.');

    const tunnelAlias = 'painel-hospedagem-exemplo-test';
    const editTunnel = '#cloudflare-edit-tunnel-' + tunnelAlias;
    const testTunnel = '#cloudflare-test-tunnel-' + tunnelAlias;
    const deleteTunnel = '#cloudflare-delete-tunnel-' + tunnelAlias;
    const activeSwitch = '#cloudflare-tunnel-active-' + tunnelAlias;
    const tunnelHealth = forwardRow + ' [data-cloudflare-tunnel-live-status]';
    const editTunnelDialog = '#cloudflare-edit-tunnel-dialog-' + tunnelAlias;
    const editTunnelForm = '#cloudflare-tunnel-edit-' + tunnelAlias;
    const activationDialog = '#cloudflare-activate-tunnel-dialog-' + tunnelAlias;
    const testTunnelDialog = '#cloudflare-registered-tunnel-diagnostic-dialog';
    const diagnosticFragment = '#cloudflare-registered-tunnel-diagnostic';
    const repairTrigger = diagnosticFragment + ' [data-cloudflare-registered-tunnel-test-result]:not([hidden]) button[data-portal-show-dialog]';
    const repairToken = 'c'.repeat(32);
    const repairDialog = '#cloudflare-tunnel-repair-' + repairToken;
    const deleteTunnelDialog = '#cloudflare-delete-tunnel-dialog-' + tunnelAlias;
    const tunnelRevision = () => evaluate(`document.querySelector('${editTunnelForm}').elements.revision.value`);
    const tunnelStatus = (active, health) => `document.querySelector('${activeSwitch}[role=switch][aria-checked=${active}]')
        && document.querySelector('${tunnelHealth}[data-tunnel-health=${health}]')`;
    const openRegisteredTunnelDialog = async (trigger, dialog) => {
        await click(trigger);
        await waitFor(`document.querySelector('${dialog}[open]')`, 'A ação de túnel não abriu o diálogo esperado: ' + dialog);
    };
    if (!await evaluate(`${tunnelStatus(false, 'pending')} && (() => {
        const row = document.querySelector('${forwardRow}');
        const buttons = [...row.querySelectorAll('.catalog-row-actions button')];
        const controls = ['${editTunnel}', '${testTunnel}', '${activeSwitch}', '${deleteTunnel}'];
        return !row.cells[1].querySelector('button') && buttons.length === controls.length
            && buttons.every((button, index) => button.matches(controls[index])
                && button.getAttribute('aria-label').includes('painel.hospedagem.exemplo.test'))
            && buttons[2].classList.contains('catalog-icon-button')
            && row.querySelector('${activeSwitch} .activation-switch-icon');
    })()`)) {
        throw new Error('Status deve mostrar só a saúde. O switch deve estar entre Testar e Excluir.');
    }
    const inactiveSwitchColor = await evaluate(`getComputedStyle(document.querySelector('${activeSwitch} .activation-switch-icon')).color`);
    await openRegisteredTunnelDialog(editTunnel, editTunnelDialog);
    if (!await evaluate(`(() => {
        const form = document.querySelector('${editTunnelForm}');
        return form.elements.hostname_label.value === 'painel' && form.elements.zone.value === 'zona-hospedagem'
            && form.elements.destination_url.value === '${externalOrigin}'
            && form.querySelector('${tunnelPreview}').value === 'painel.hospedagem.exemplo.test';
    })()`)) throw new Error('Editar túnel não carregou os dados salvos.');
    const changedOrigin = 'http://nova-origem.exemplo.test:9090';
    const changedHostname = 'painel-equipe.tuneis.exemplo.test';
    await fillTunnel({ hostname_label: 'painel-equipe', zone: 'zona-tuneis', destination_url: changedOrigin }, editTunnelForm);
    await waitFor(`document.querySelector('${editTunnelForm} ${tunnelPreview}').value === '${changedHostname}'`,
        'Editar hostname e zona não recalculou o DNS completo.');
    const editRevision = await tunnelRevision();
    await click(editTunnelDialog + ' button[type=submit]');
    await waitFor(`!document.querySelector('${editTunnelDialog}[open]')
        && document.querySelector('${forwardRow}')?.textContent.includes('${changedHostname}')
        && document.querySelector('${forwardRow}')?.textContent.includes('${changedOrigin}')
        && window.testPageInstance === 'portal'`, 'O término da edição não atualizou a linha via AJAX.');
    await waitFor(hasNotification('success', 'Configuração do túnel salva.'), 'A edição do túnel não foi confirmada.');

    await openRegisteredTunnelDialog(activeSwitch, activationDialog);
    if (!await evaluate(`document.querySelector('${activationDialog}[open]').textContent.includes('${changedHostname}')`)) {
        throw new Error('A confirmação de primeira ativação não identificou o hostname.');
    }
    await click(activationDialog + ' [data-portal-close-dialog]');
    await waitFor(`!document.querySelector('${activationDialog}[open]') && ${tunnelStatus(false, 'pending')}`,
        'Cancelar a ativação alterou o status do túnel.');
    if (tunnelActions.length !== 1) throw new Error('A ativação foi enviada sem confirmação.');
    await openRegisteredTunnelDialog(activeSwitch, activationDialog);
    const activateRevision = await tunnelRevision();
    await click(activationDialog + ' button[type=submit]');
    await waitFor(`!document.querySelector('${activationDialog}[open]') && ${tunnelStatus(true, 'active')}
        && document.querySelector('${tunnelHealth}').textContent.includes('Conectado')`,
        'Confirmar a ativação não mudou o switch e a saúde operacional.');
    await waitFor(hasNotification('success', 'Túnel marcado como ativo.'), 'A ativação do túnel não foi confirmada.');
    if (await evaluate(`getComputedStyle(document.querySelector('${activeSwitch} .activation-switch-icon')).color`) === inactiveSwitchColor) {
        throw new Error('O ícone de ativação conservou a cor do estado inativo.');
    }

    const checkRevision = await tunnelRevision();
    await evaluate(`window.originalTunnelRow = document.querySelector('${forwardRow}');
        window.originalTunnelHealth = document.querySelector('${tunnelHealth}');
        window.originalTunnelTestDialog = document.querySelector('${testTunnelDialog}');
        window.originalTunnelDiagnostic = document.querySelector('${diagnosticFragment}')`);
    await openRegisteredTunnelDialog(testTunnel, testTunnelDialog);
    await waitFor(`document.querySelector('${testTunnelDialog}[open] ${diagnosticFragment} form[data-portal-poll]')`,
        'O diagnóstico de túnel não iniciou o acompanhamento da operação.');
    await waitFor(`document.querySelector('${testTunnelDialog}[open] ${diagnosticFragment}').textContent.includes('${changedHostname}')
        && document.querySelectorAll('${diagnosticFragment} .cloudflare-diagnostic-check').length === 3
        && document.querySelector('${diagnosticFragment} [data-check-state=ok]')
        && document.querySelector('${diagnosticFragment} [data-check-state=pending]')
        && document.querySelector('${diagnosticFragment}').textContent.includes('Ingress e CNAME confirmados.')
        && originalTunnelTestDialog.isConnected && !originalTunnelDiagnostic.isConnected && originalTunnelRow.isConnected
        && window.testPageInstance === 'portal'`, 'O diagnóstico não atualizou apenas as verificações dentro do diálogo aberto.');
    await evaluate('testRefreshTunnelHealth()');
    if (!await evaluate(`${tunnelStatus(true, 'active')} && originalTunnelTestDialog.open && originalTunnelHealth.isConnected`)) {
        throw new Error('A consulta periódica alterou o status ou fechou o diálogo durante o diagnóstico.');
    }
    await click(testTunnelDialog + ' > .form-footer > [data-portal-close-dialog]');
    await waitFor(`!document.querySelector('${testTunnelDialog}[open]') && document.activeElement.id === '${testTunnel.slice(1)}'`,
        'Fechar o diagnóstico não devolveu o foco ao botão da linha.');
    await evaluate('testRefreshTunnelHealth()');
    if (!await evaluate(`${tunnelStatus(true, 'degraded')}
        && originalTunnelHealth.title === 'A origem de teste está instável.'
        && originalTunnelHealth.textContent.includes('Publicação degradada')
        && originalTunnelRow.isSameNode(document.querySelector('${forwardRow}')) && originalTunnelHealth.isConnected
        && originalTunnelTestDialog.isConnected && !originalTunnelTestDialog.open && window.testPageInstance === 'portal'
        && document.activeElement.id === '${testTunnel.slice(1)}'`)) {
        throw new Error('A consulta periódica não atualizou somente a saúde do túnel preservando a página, a linha e o foco.');
    }

    const repeatedCheckRevision = await tunnelRevision();
    await openRegisteredTunnelDialog(testTunnel, testTunnelDialog);
    await waitFor(`document.querySelector('${repairTrigger}:enabled')`, 'O diagnóstico não ofereceu a correção do conector.');
    await openRegisteredTunnelDialog(repairTrigger, repairDialog);
    if (!await evaluate(`document.querySelector('${repairDialog}[open]').textContent.includes('Reinicia apenas o conector')`)) {
        throw new Error('A confirmação de correção não explicou qual recurso será alterado.');
    }
    await click(repairDialog + ' [data-portal-close-dialog]');
    await waitFor(`!document.querySelector('${repairDialog}[open]') && document.querySelector('${testTunnelDialog}[open]')`,
        'Cancelar a correção fechou o diagnóstico.');
    if (tunnelActions.some(([action]) => action === 'cloudflare:repair_registered_tunnel')) {
        throw new Error('A correção foi enviada sem confirmação.');
    }
    await openRegisteredTunnelDialog(repairTrigger, repairDialog);
    const repairRevision = await tunnelRevision();
    await click(repairDialog + ' button[type=submit]');
    try {
        await waitFor(`originalTunnelTestDialog.open && !document.querySelector('${repairDialog}[open]')
            && document.querySelector('${diagnosticFragment}').textContent.includes('HTTPS confirmado após reiniciar o conector.')
            && !document.querySelector('${repairTrigger}') && ${tunnelStatus(true, 'active')}
            && window.testPageInstance === 'portal'`, 'A correção não atualizou o diagnóstico e a saúde da tabela por AJAX.');
    } catch (error) {
        const state = await evaluate(`({
            diagnostic: document.querySelector('${diagnosticFragment}')?.innerText,
            health: document.querySelector('${tunnelHealth}')?.innerText,
            dialogs: [...document.querySelectorAll('dialog[open]')].map(dialog => dialog.id),
            notifications: [...document.querySelectorAll('[data-portal-notification]')].map(notice => notice.textContent.trim()),
        })`);
        throw new Error(error.message + ' ' + JSON.stringify({state, tunnelActions, tunnelPolls}));
    }
    await click(testTunnelDialog + ' > .form-footer > [data-portal-close-dialog]');
    await waitFor(`!originalTunnelTestDialog.open && document.activeElement.id === '${testTunnel.slice(1)}'`,
        'O diagnóstico atualizado não devolveu o foco ao novo botão da linha.');

    const deactivateRevision = await tunnelRevision();
    await click(activeSwitch);
    await waitFor(`${tunnelStatus(false, 'inactive')} && !document.querySelector('${activationDialog}[open]')
        && document.querySelector('${tunnelHealth}').textContent.includes('Conector parado')`,
        'Desativar o túnel não atualizou o switch da linha.');
    await waitFor(hasNotification('success', 'Túnel desativado.'), 'A desativação do túnel não foi confirmada.');

    await openRegisteredTunnelDialog(deleteTunnel, deleteTunnelDialog);
    if (!await evaluate(`document.querySelector('${deleteTunnelDialog}[open]').textContent.includes('${changedHostname}')`)) {
        throw new Error('A confirmação de exclusão não identificou o hostname.');
    }
    await click(deleteTunnelDialog + ' [data-portal-close-dialog]');
    await waitFor(`!document.querySelector('${deleteTunnelDialog}[open]') && document.querySelector('${forwardRow}')`,
        'Cancelar a exclusão alterou a lista de túneis.');
    if (tunnelActions.length !== 6) throw new Error('A exclusão foi enviada sem confirmação.');
    await openRegisteredTunnelDialog(deleteTunnel, deleteTunnelDialog);
    const removeRevision = await tunnelRevision();
    await click(deleteTunnelDialog + ' button[type=submit]');
    await waitFor(`!document.querySelector('${deleteTunnelDialog}[open]') && !document.querySelector('${forwardRow}')
        && document.querySelector('${instanceRow}') && window.testPageInstance === 'portal'`,
        'Confirmar a exclusão não removeu somente a linha selecionada por AJAX.');
    await waitFor(hasNotification('success', 'Túnel excluído.'), 'A exclusão do túnel não foi confirmada.');

    if (JSON.stringify(tunnelActions) !== JSON.stringify([
        ['cloudflare:update_tunnel', editRevision, tunnelAlias, '1', null, 'painel-equipe', 'zona-tuneis', 'forward', changedOrigin, null],
        ['cloudflare:set_tunnel_active', activateRevision, tunnelAlias, '1', '1', null, null, null, null, null],
        ['cloudflare:test_registered_tunnel', checkRevision, tunnelAlias, null, null, null, null, null, null, null],
        ['cloudflare:test_registered_tunnel', repeatedCheckRevision, tunnelAlias, null, null, null, null, null, null, null],
        ['cloudflare:repair_registered_tunnel', repairRevision, tunnelAlias, '1', null, null, null, null, null, repairToken],
        ['cloudflare:set_tunnel_active', deactivateRevision, tunnelAlias, '1', '0', null, null, null, null, null],
        ['cloudflare:delete_registered_tunnel', removeRevision, tunnelAlias, '1', null, null, null, null, null, null],
    ]) || tunnelPolls.join() !== ['2', '3', '5', '5', '5', '5', '7', '4', '6'].map(digit => digit.repeat(32)).join()
        || tunnelPostSections.some(section => section !== '?section=cloudflare&tab=tuneis')) {
        throw new Error('As ações de túnel não enviaram confirmação, revisão e consultas da operação para a nova página.');
    }
    if (await evaluate(tunnelError)) throw new Error('A atualização dos fragmentos reapresentou o aviso de túnel dispensado.');

    await evaluate(`const supports = CSS.supports.bind(CSS); CSS.supports = (...args) =>
        args[0] === 'field-sizing' ? false : supports(...args);
        document.querySelector('#settings-drawer a[href="?section=conversas"]').click()`);
    await waitFor("document.querySelector('#portal-view[data-portal-chat=preview] [data-chat-input]')", 'A navegação não abriu a prévia de conversas.');
    await evaluate(`window.chatDraft = document.querySelector('[data-chat-input]');
        chatDraft.style.fieldSizing = 'fixed'; window.singleLine = chatDraft.clientHeight;
        chatDraft.value = 'Linha do rascunho\\n'.repeat(80);
        chatDraft.dispatchEvent(new Event('input', {bubbles:true}))`);
    await waitFor("chatDraft.clientHeight > singleLine * 2 && chatDraft.scrollHeight > chatDraft.clientHeight && chatDraft.clientHeight <= document.querySelector('[data-chat]').clientHeight * .35 + 2", 'O compositor da prévia não cresceu até o limite.');
    await evaluate("chatDraft.value = ''; chatDraft.dispatchEvent(new Event('input', {bubbles:true}));");
    await waitFor("chatDraft.clientHeight === singleLine", 'O compositor da prévia não voltou a uma linha.');
    await evaluate(`(() => {
        window.chatDraft = document.querySelector('[data-chat-input]');
        window.chatDraft.value = 'Rascunho no portal';
        const drawer = document.querySelector('#settings-drawer');
        if (drawer.inert) document.querySelector('[data-settings-toggle]').click();
        if (drawer.dataset.settingsView === 'main') drawer.querySelector('[data-settings-next]').click();
        drawer.querySelector('nav[data-drawer-view=settings]:not([hidden]) a[href="?section=skills"]').click();
    })()`);
    await waitFor("document.querySelector('[data-skills-list]')", 'A saída de Conversas não abriu as configurações.');
    await evaluate("history.back()");
    await waitFor("window.chatDraft.isConnected && window.chatDraft.value === 'Rascunho no portal'", 'O histórico descartou um rascunho de Conversas.');

    await command('Network.clearBrowserCookies');
    const access = await evaluate("(async () => { const r = await fetch('?section=skills', {headers:{Accept:'application/json'}}); return {status:r.status, markup: (await r.json()).markup}; })()");
    if (access.status !== 401 || access.markup) throw new Error('A navegação JSON aceitou uma sessão ausente.');
"""


def test_portal_updates_in_place_with_protected_navigation(tmp_path: Path) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    shutil.copytree(ROOT / "onmyoji-daemon/src", tmp_path / "onmyoji-daemon/src", ignore=shutil.ignore_patterns("__pycache__"))
    module = tmp_path / "onmyoji-daemon/src/onmyoji_daemon/cloudflare_tunnel/web.py"
    module.write_text(PYTHON_BRIDGE, encoding="utf-8")
    (tmp_path / "tmp/web-ui").mkdir(parents=True)
    config = tmp_path / "configs/onmyoji-system.toml"
    config.parent.mkdir()
    config.write_text(
        'schema_version = 2\n[shikigami]\nidentity = "Instância de teste"\n'
        f'[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n',
        encoding="utf-8",
    )
    catalog = config.parent / "shikigami" / "skills.toml"
    catalog.parent.mkdir()
    catalog.write_text('schema_version = 1\n[skills.fixture]\nmode = "managed_copy"\nenabled = false\n', encoding="utf-8")
    skill = tmp_path / "shikigami-skills" / "fixture" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("# Skill de teste\n", encoding="utf-8")
    create_admin(php, tmp_path)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    base = f"http://{address}"
    environment = {key: value for key, value in os.environ.items() if key != "ONMYOJI_WEBUI_PROXY_TOKEN"}
    client, cookies = new_browser()
    detached_output = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    with subprocess.Popen([php, "-S", address, "-t", "webui/public"], cwd=tmp_path, env=environment, **detached_output) as server:
        try:
            sign_in(client, base, server=server)
            run_browser_check(tmp_path, base, cookies, PORTAL_CHECK, timeout=120)
            assert "enabled = true" in catalog.read_text(encoding="utf-8")
        finally:
            server.terminate()


TUNNEL_INCLUDE_CHECK = r"""
    await command('Page.navigate', {url: base + '/?section=cloudflare&tab=tuneis'});
    const button = '#cloudflare-include-tunnel';
    const dialog = '#cloudflare-include-tunnel-dialog';
    const warningSelector = '[data-portal-notification=warning]';
    await waitFor(`document.readyState === 'complete' && document.querySelector('${button}')`,
        'A página de Túneis não carregou.');
    const warningShown = `[...document.querySelectorAll('${warningSelector}')].some(notice =>
        notice.getClientRects().length && notice.textContent.includes(${JSON.stringify(expectedWarning)}))`;
    if (!await evaluate(`document.querySelector('${button}').matches(':enabled')`)) {
        throw new Error('Incluir túnel deve continuar disponível mesmo quando faltam pré-requisitos.');
    }
    if (expectedWarning && await evaluate(warningShown)) {
        throw new Error('Entrar em Túneis exibiu o aviso antes de clicar em Incluir túnel.');
    }
    await evaluate(`window.originalTunnelPage = document.querySelector('#portal-view'); document.querySelector('${button}').click();`);
    if (expectedWarning) {
        await waitFor(warningShown, 'O clique em Incluir túnel não explicou o que precisa ser configurado.');
    }
    if (canRegister) {
        await waitFor(`document.querySelector('${dialog}[open]')`, 'O catálogo disponível não abriu o cadastro.');
        if (expectedWarning && !await evaluate(`document.querySelector('${dialog}[open] ${warningSelector}')?.textContent
            .includes(${JSON.stringify(expectedWarning)})`)) {
            throw new Error('O aviso do executável ausente não ficou visível no diálogo de cadastro.');
        }
        if (!expectedWarning && await evaluate(`[...document.querySelectorAll('${warningSelector}')]
            .some(notice => notice.textContent.includes('Selecione ou instale o cloudflared'))`)) {
            throw new Error('A inclusão apresentou o aviso do executável mesmo com o cloudflared disponível.');
        }
        await evaluate(`(() => {
            const form = document.querySelector('#cloudflare-tunnel-new');
            form.elements.hostname_label.value = 'painelexemplo';
            form.elements.hostname_label.dispatchEvent(new Event('input', {bubbles: true}));
            form.elements.zone.value = 'zona-tuneis';
            form.elements.zone.dispatchEvent(new Event('change', {bubbles: true}));
            document.querySelector('${dialog} button[type=submit]').click();
        })()`);
        await waitFor(`!document.querySelector('${dialog}[open]') &&
            document.querySelector('#cloudflare-tunnel-record-painelexemplo-tuneis-exemplo-test')`,
            'Salvar não atualizou o cadastro local do túnel.');
    } else if (await evaluate(`document.querySelector('${dialog}[open]')`)) {
        throw new Error('O clique abriu um formulário sem os dados obrigatórios de conta e zona.');
    }
    if (!await evaluate("window.originalTunnelPage === document.querySelector('#portal-view')")) {
        throw new Error('O clique em Incluir túnel recarregou a página.');
    }
"""


@pytest.mark.parametrize(("account", "binary_available", "expected_warning"), [
    ("", True, "Cadastre uma conta Cloudflare em Configurações > Cloudflare > Contas e Zonas antes de incluir túneis."),
    ("equipe-sem-zona", True, "Cadastre um domínio em Configurações > Cloudflare > Contas e Zonas antes de incluir túneis."),
    ("equipe-nova", False, "Selecione ou instale o cloudflared em Configurações > Cloudflare > Executável para ativar o túnel."),
    ("equipe-nova", True, ""),
], ids=["sem-conta", "sem-zona", "sem-executavel", "pronto"])
def test_include_tunnel_explains_prerequisites_after_click(
    tmp_path: Path, account: str, binary_available: bool, expected_warning: str,
) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    bridge = tmp_path / "onmyoji-daemon/src/onmyoji_daemon/cloudflare_tunnel/web.py"
    bridge.parent.mkdir(parents=True)
    bridge.write_text(PYTHON_BRIDGE, encoding="utf-8")
    config = tmp_path / "configs/onmyoji-system.toml"
    config.parent.mkdir()
    config.write_text(
        f'schema_version = 2\n[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n', encoding="utf-8",
    )
    directory = tmp_path / "tmp"
    directory.mkdir()
    catalog_file = directory / "accounts.json"
    catalog = {"revision": 3, "accounts": [{"alias": account}] if account else [], "zones": []}
    catalog_file.write_text(json.dumps(catalog), encoding="utf-8")
    if not binary_available:
        (directory / "cloudflared-unavailable").touch()

    create_admin(php, tmp_path)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    base = f"http://{address}"
    environment = {key: value for key, value in os.environ.items() if key != "ONMYOJI_WEBUI_PROXY_TOKEN"}
    client, cookies = new_browser()
    can_register = account == "equipe-nova"
    script = (
        f"const expectedWarning = {json.dumps(expected_warning)};\n"
        f"const canRegister = {json.dumps(can_register)};\n"
        + TUNNEL_INCLUDE_CHECK
    )
    with subprocess.Popen([php, "-S", address, "-t", "webui/public"], cwd=tmp_path, env=environment,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        try:
            sign_in(client, base, server=server)
            run_browser_check(tmp_path, base, cookies, script)
        finally:
            server.terminate()
    saved = json.loads(catalog_file.read_text(encoding="utf-8"))
    if can_register:
        assert saved["tunnels"][0]["hostname"] == "painelexemplo.tuneis.exemplo.test"
        assert saved["tunnels"][0]["enabled"] is False
    else:
        assert saved == catalog


UPDATE_GUIDE_WORKER = """<?php
require __DIR__ . '/src/update.php';
$root = dirname(__DIR__);
$job = updateReadJob($root);
if ($job === null || $job['id'] !== $argv[1] || $job['operation'] !== 'merge') {
    exit(2);
}
$job['status'] = 'running';
$job['phase'] = 'pull';
$job['step'] = 'fetch';
$job['message'] = WEBUI_UPDATE_JOB_STEPS[$job['step']];
updateWriteJob($root, $job);
$failPull = updateDirectory($root) . '/fixture-fail-pull';
if (is_file($failPull)) {
    unlink($failPull);
    $job['status'] = 'error';
    $job['message'] = 'O upstream mudou durante a revisão de teste.';
    $job['finished'] = time();
    updateWriteJob($root, $job);
    exit;
}
usleep(3300000);
$job['step'] = 'merge';
$job['message'] = WEBUI_UPDATE_JOB_STEPS[$job['step']];
updateWriteJob($root, $job);
$result = updateGit($root, ['merge', '--no-ff', '-m', $job['commitMessage'], WEBUI_UPDATE_UPSTREAM], 15);
if ($result['code'] === 0) {
    $job['phase'] = 'daemon';
    $job['step'] = 'start';
    $job['deadline'] = time() + 20;
    $job['message'] = WEBUI_UPDATE_JOB_STEPS[$job['step']];
    updateWriteJob($root, $job);
    usleep(7000000);
    $job['status'] = 'success';
    $job['message'] = 'Upstream integrado e daemon retomado.';
    $job['reload'] = true;
    $job['restarted'] = true;
} else {
    $job['status'] = 'error';
    $job['message'] = 'O merge do teste falhou.';
}
$job['finished'] = time();
updateWriteJob($root, $job);
"""


UPDATE_GUIDE_CHECK = r"""
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const fetchPortal = window.fetch.bind(window);
        window.fetch = (resource, options) => {
            const query = new URL(resource, location.href).searchParams;
            const action = options?.body?.get?.('action');
            if (action === 'update:preserve-local') {
                return new Promise((resolve, reject) => {
                    window.resumePreservation = () => fetchPortal(resource, options).then(resolve, reject);
                });
            }
            if (query.get('check-update') === '1') {
                if (query.get('refresh-upstream') === '1') {
                    window.liveUpstreamChecks = (window.liveUpstreamChecks ?? 0) + 1;
                    if (window.pauseUpstreamCheck) {
                        window.pauseUpstreamCheck = false;
                        return new Promise((resolve, reject) => {
                            window.resumeUpstreamCheck = () => fetchPortal(resource, options).then(resolve, reject);
                        });
                    }
                }
                if (!sessionStorage.getItem('fixtureUpdateCheckStarted') && !window.resumeInitialUpdateCheck) {
                    return new Promise((resolve, reject) => {
                        window.resumeInitialUpdateCheck = () => {
                            sessionStorage.setItem('fixtureUpdateCheckStarted', '1');
                            return fetchPortal(resource, options).then(resolve, reject);
                        };
                    });
                }
                if (!window.failedDaemonPoll && document.querySelector('[data-update-phase=pull][data-state=running]')) {
                    return fetchPortal(resource, options).then(async (response) => {
                        const {markup} = await response.clone().json();
                        if (markup?.includes('data-job-phase="daemon"')) {
                            window.failedDaemonPoll = true;
                            throw new TypeError('O painel do teste está reiniciando.');
                        }
                        return response;
                    });
                }
            }
            return fetchPortal(resource, options);
        };
    })()`});
    await command('Page.navigate', {url: base + '/?section=visao-geral'});
    const guide = '[data-update-guide]';
    const trigger = '#update-guide-trigger';
    const refresh = '#update-refresh-button';
    const dialog = 'dialog[data-update-guide-dialog][open]';
    const newerVersion = '.kpi-increase[aria-label="Versão mais recente disponível"]';
    const systemKpi = '#portal-view[data-portal-view=visao-geral] #system-kpi';
    const progress = 'ol[data-update-progress]';
    const phase = name => `${progress} [data-update-phase="${name}"]`;
    const phaseMatches = (name, state) => `document.querySelector('${phase(name)}[data-state="${state}"]')`;
    const openOverview = async () => {
        const previousDocument = await evaluate('performance.timeOrigin');
        await evaluate(`(() => {
            const drawer = document.querySelector('#settings-drawer');
            if (drawer.inert) document.querySelector('[data-settings-toggle]').click();
            if (drawer.dataset.settingsView === 'settings') drawer.querySelector('[data-settings-back]').click();
            drawer.querySelector('a[href="?section=visao-geral"]').click();
        })()`);
        await waitFor(`performance.timeOrigin === ${previousDocument} && document.querySelector('${systemKpi}')`,
            'A Visão geral não mostrou o indicador do sistema pela navegação AJAX.');
    };
    const checkSystemKpi = async (state, version, daemonVersion = '2026.12.02.7', label = 'Atualização disponível') => {
        await waitFor(`(() => {
            const kpi = document.querySelector('${systemKpi}');
            const topbar = document.querySelector('#portal-update [data-update-indicator]');
            const daemon = [...document.querySelectorAll('.summary-grid > .kpi-card')]
                .find(card => card.querySelector('dt')?.textContent.trim() === 'Daemon');
            if (kpi?.querySelector('dt')?.textContent.trim() !== 'Sistema'
                || kpi.querySelector('dd')?.innerText.trim() !== ${JSON.stringify(version)}
                || daemon?.querySelector('dd')?.innerText.trim() !== ${JSON.stringify('Processo · ' + daemonVersion)}) return false;
            const current = kpi.querySelector('[data-system-update=current]');
            const available = kpi.querySelector('[data-system-update=available]');
            const expected = ${JSON.stringify(state)};
            if (Boolean(current?.getClientRects().length) !== (expected === 'current')
                || Boolean(available?.getClientRects().length) !== (expected === 'available')) return false;
            if (expected === 'pending') return true;
            const visible = expected === 'current' ? current : available;
            return topbar.dataset.updateState === expected
                && getComputedStyle(visible).color === getComputedStyle(topbar).color
                && (expected === 'current'
                    ? current.getAttribute('aria-label') === 'Sistema atualizado'
                    : available.matches('a[href="?section=git"]') && available.title === ${JSON.stringify(label)}
                        && available.getAttribute('aria-label') === ${JSON.stringify(label + '. Abrir atualização do sistema')});
        })()`, 'O indicador do sistema não mostrou a versão instalada e o estado esperado: ' + state + '.');
    };
    const checkUpdateIndicator = async (kind, token, label) => {
        if (!await evaluate(`(() => {
            const indicator = document.querySelector('#portal-update [data-update-indicator]');
            const icon = indicator?.querySelector('svg');
            const headingIcon = document.querySelector('#portal-view .page-header > svg');
            if (!icon || !headingIcon || icon.innerHTML !== headingIcon.innerHTML) return false;

            const style = getComputedStyle(icon);
            const expectedColor = style.getPropertyValue(${JSON.stringify(token)}).trim();
            const color = document.createElement('canvas').getContext('2d');
            color.fillStyle = style.color;
            const actualColor = color.fillStyle;
            color.fillStyle = expectedColor;
            return expectedColor && actualColor === color.fillStyle
                && indicator.classList.contains(${JSON.stringify('updates-link--' + kind)})
                && indicator.title === ${JSON.stringify(label)}
                && indicator.getAttribute('aria-label') === ${JSON.stringify(label + ' · Atualização do sistema')};
        })()`)) throw Error('O indicador da barra superior deve usar o ícone e a cor da atualização no estado ' + kind + '.');
    };
    const waitForGuide = async (condition, message) => {
        try {
            await waitFor(condition, message);
        } catch (error) {
            const state = await evaluate(`({
                stage: document.querySelector('${guide}')?.dataset.updateGuide,
                status: document.querySelector('${guide}')?.innerText,
                dialog: document.querySelector('${dialog}')?.dataset.updateGuideStage,
                notices: [...document.querySelectorAll('[data-portal-notification]')].map(notice => notice.textContent.trim()),
            })`);
            throw new Error(error.message + ' ' + JSON.stringify(state));
        }
    };
    await waitFor("typeof window.resumeInitialUpdateCheck === 'function'", 'A Visão geral não iniciou a consulta existente.');
    await checkSystemKpi('pending', '2026.12.02.9');
    await evaluate("document.querySelector('[data-update-indicator]').click()");
    await waitFor(`document.querySelector('${refresh}:disabled[data-portal-busy]')`,
        'A tela deveria indicar a espera durante a consulta do cabeçalho.');
    await evaluate('window.resumeInitialUpdateCheck()');
    await waitFor(`window.liveUpstreamChecks === 1 && document.querySelector('${guide}[data-update-guide=restart]') &&
        document.querySelector('${trigger}:enabled') && document.querySelector('${refresh}:enabled') &&
        document.querySelector('[data-update-indicator][data-update-checked]:not([data-update-loading])')`,
        'O código atualizado e o daemon anterior devem liberar a opção de reinício.');
    await checkUpdateIndicator('current', '--mint', 'Instância atualizada');
    await evaluate(`(() => {
        const view = document.querySelector('#portal-view[data-portal-view="git"]');
        const heading = view.querySelector('.page-header');
        const indicators = [...view.querySelectorAll('.summary-grid > .kpi-card')];
        if (heading?.querySelector('h1')?.textContent.trim() !== 'Atualização do sistema'
            || !heading.querySelector(':scope > svg')
            || indicators.map(card => card.querySelector('dt').textContent.trim()).join(',') !==
                'Versão do upstream,Versão instalada,Versão do daemon'
            || indicators.map(card => card.querySelector('dd').textContent.trim()).join(',') !== '2026.12.02.9,2026.12.02.9,2026.12.02.7'
            || !indicators.every(card => card.querySelector('dt > svg'))
            || indicators[0].querySelector('.kpi-increase') || indicators[1].querySelector('.kpi-increase')
            || !indicators[2].querySelector('.kpi-increase')) {
            throw Error('A atualização precisa usar o cabeçalho e os indicadores compartilhados.');
        }
        const panels = [...view.querySelectorAll('.workspace-panels > .content-panel')];
        if (panels.map(panel => panel.id).join(',') !== 'details,update-guide,update-local-changes-panel') {
            throw Error('Estado atual, atualização e alterações locais precisam usar o painel compartilhado.');
        }
        for (const panel of panels) {
            const header = panel.querySelector(':scope > .panel-header');
            if (!header?.querySelector('h2') || header.querySelector('h2').id !== panel.getAttribute('aria-labelledby')
                || getComputedStyle(header).borderBlockEndWidth !== '2px'
                || Math.abs(header.getBoundingClientRect().width - panel.clientWidth) > 1) {
                throw Error('O cabeçalho precisa identificar o painel e marcar sua largura interna: ' + panel.id);
            }
        }
        const rows = view.querySelectorAll('#details > .detail-list-plain > .detail-row');
        if (rows.length < 2 || [...rows].some(row => getComputedStyle(row).borderBlockStartWidth !== '0px')) {
            throw Error('Os dados do estado atual precisam aparecer em linhas compactas sem divisórias.');
        }
    })()`);
    for (const width of [1024, 360, 320]) {
        await command('Emulation.setDeviceMetricsOverride', {width, height: 640, deviceScaleFactor: 1, mobile: false});
        const controls = await evaluate(`(() => {
            const card = document.querySelector('${guide}');
            const left = document.querySelector('${refresh}');
            const right = document.querySelector('${trigger}');
            const footer = left.closest('.form-footer');
            return {sameFooter: card.contains(right) && footer === right.closest('.form-footer'),
                secondary: left.matches('.primary-button.secondary-button'),
                primary: right.matches('.primary-button:not(.secondary-button)'),
                left: left.getBoundingClientRect().toJSON(), right: right.getBoundingClientRect().toJSON(),
                footer: footer.getBoundingClientRect().toJSON(),
                divider: getComputedStyle(footer).borderBlockStartWidth,
                fitsViewport: document.documentElement.scrollWidth <= innerWidth,
                label: right.innerText.trim(), hasUac: card.textContent.includes('UAC')};
        })()`);
        const insideFooter = [controls.left, controls.right].every(button =>
            button.left >= controls.footer.left && button.right <= controls.footer.right);
        const ordered = controls.left.right <= controls.right.left
            || (width === 320 && controls.left.bottom <= controls.right.top);
        if (!controls.sameFooter || !insideFooter || !ordered || !controls.fitsViewport || !controls.secondary
            || !controls.primary || controls.divider !== '0px' || controls.label !== 'Reiniciar daemon' || controls.hasUac) {
            throw new Error('Os controles devem conservar a ordem e o estilo do painel a ' + width + 'px: ' + JSON.stringify(controls));
        }
    }
    await command('Emulation.clearDeviceMetricsOverride');
    await evaluate(`document.querySelector('${trigger}').click()`);
    await waitFor(`document.querySelector('${dialog} input[name="action"][value="update:restart-daemon"]')`,
        'O botão de reinício deve abrir a confirmação própria.');
    await evaluate(`document.querySelector('${dialog} [data-portal-close-dialog]').click()`);

    const {execFileSync} = await import('node:child_process');
    execFileSync('git', ['switch', '--quiet', '-C', 'main', 'next-version'], {cwd: 'upstream'});
    await openOverview();
    await evaluate(`(() => {
        window.pauseUpstreamCheck = true;
        document.querySelector('[data-update-indicator]').click();
    })()`);
    await waitFor("typeof window.resumeUpstreamCheck === 'function'", 'Ao abrir a tela, a consulta deve ignorar o cache.');
    if (!await evaluate(`(() => {
        const button = document.querySelector('${refresh}');
        const label = button.querySelector('[data-portal-busy-label]');
        return button.matches(':disabled[data-portal-busy].secondary-button')
            && button.form.matches('[aria-busy="true"]')
            && label.textContent.trim() === 'Verificando…' && getComputedStyle(label).visibility === 'visible'
            && getComputedStyle(label, '::before').borderTopStyle === 'solid';
    })()`)) throw Error('Consultar upstream deve mostrar o carregamento no próprio botão secundário.');
    await evaluate('window.resumeUpstreamCheck()');
    await waitFor(`document.querySelector('${guide}[data-update-guide=local]') &&
        document.querySelector('${trigger}:enabled') && document.querySelector('${refresh}:enabled:not([data-portal-busy])')`,
        'A consulta não liberou a atualização no próprio cartão.');
    await checkUpdateIndicator('available', '--gold', 'Atualização disponível');
    await openOverview();
    await checkSystemKpi('available', '2026.12.02.9');
    await evaluate(`document.querySelector('${systemKpi} [data-system-update=available]').click()`);
    await waitFor(`window.resumeInitialUpdateCheck && location.search === '?section=git'
        && document.querySelector('${guide}[data-update-guide=local]') && document.querySelector('${refresh}:enabled')`,
        'O alerta de atualização do KPI não abriu a tela de atualização sem recarregar a página.');
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 640, deviceScaleFactor: 1, mobile: false});
    if (!await evaluate(`(() => {
        const [upstream, installed, daemon] = document.querySelectorAll('#portal-view .summary-grid .kpi-card');
        const value = installed.querySelector('dd');
        const marker = value.querySelector('${newerVersion}');
        const daemonMarker = daemon.querySelector('.kpi-increase');
        if (!marker || !daemonMarker || upstream.querySelector('.kpi-increase')
            || upstream.querySelector('dd').textContent.trim() !== '2026.12.02.10'
            || daemon.querySelector('dd').textContent.trim() !== '2026.12.02.7'
            || document.querySelector('${trigger}').innerText.trim() !== 'Atualizar Shikigami') return false;
        const texts = document.createTreeWalker(value, NodeFilter.SHOW_TEXT);
        let versionText = texts.nextNode();
        while (versionText && versionText.textContent.trim() !== '2026.12.02.9') versionText = texts.nextNode();
        if (!versionText) return false;
        const version = document.createRange();
        version.selectNodeContents(versionText);
        const style = getComputedStyle(marker);
        const mint = style.getPropertyValue('--mint').trim();
        const color = document.createElement('canvas').getContext('2d');
        color.fillStyle = style.color;
        const actualColor = color.fillStyle;
        color.fillStyle = mint;
        const bounds = marker.getBoundingClientRect();
        return mint && actualColor === color.fillStyle && getComputedStyle(daemonMarker).color === style.color && bounds.width > 0
            && bounds.left >= version.getBoundingClientRect().right && bounds.right <= value.getBoundingClientRect().right;
    })()`)) throw Error('As versões instalada e do daemon devem indicar atualização sem trocar a prioridade do botão.');
    await evaluate(`document.querySelector('#update-local-changes-review-trigger').click()`);
    await waitFor("document.querySelector('#update-local-changes-review[open] [data-update-local-path]')",
        'A revisão de alterações locais não permaneceu independente.');
    if (!await evaluate(`(() => {
        const logo = '.panel-header > svg[aria-hidden="true"] > path[fill="currentColor"]';
        const panel = document.querySelector('#update-local-changes-panel > ' + logo);
        const review = document.querySelector('#update-local-changes-review[open] > ' + logo);
        const headerIcon = document.querySelector('#update-guide > .panel-header > svg');
        const headerColor = getComputedStyle(headerIcon).color;
        return panel && review && panel.getAttribute('d') === review.getAttribute('d')
            && getComputedStyle(panel).fill === headerColor && getComputedStyle(review).fill === headerColor;
    })()`)) throw Error('A logomarca do Git deve usar a mesma cor dos outros ícones de painel.');
    const checkReviewDialog = async selector => {
        if (!await evaluate(`(() => {
            const modal = document.querySelector(${JSON.stringify(selector)});
            const body = modal.querySelector('.portal-dialog-body');
            const frame = body.querySelector('.data-table-frame');
            const table = frame?.querySelector('table.data-table[data-update-local-changes]');
            const close = modal.querySelector('[data-portal-close-dialog].secondary-button');
            const bounds = modal.getBoundingClientRect();
            return modal.matches(':modal') && modal.querySelector('h2')?.id === modal.getAttribute('aria-labelledby')
                && close === document.activeElement && table?.caption?.textContent.trim() === 'Alterações encontradas pelo Git'
                && table.querySelector('tbody th[scope="row"] code')?.textContent === 'notas.txt'
                && bounds.left >= 0 && bounds.right <= innerWidth && body.scrollWidth <= body.clientWidth + 1;
        })()`)) throw Error('A revisão deve usar o diálogo e a tabela compartilhados dentro da largura da tela.');
    };
    await checkReviewDialog('#update-local-changes-review[open]');
    await evaluate("document.querySelector('#update-local-changes-review [data-portal-close-dialog]').click()");

    await evaluate(`document.querySelector('${trigger}').click()`);
    await waitFor(`document.querySelector('${dialog}[data-update-guide-stage=local] input[value=stash]:checked') &&
        document.querySelector('${dialog} [data-update-local-path] code')?.textContent === 'notas.txt'`,
        'O assistente não abriu a escolha de preservação.');
    await checkReviewDialog(dialog);
    if (!await evaluate(`(() => {
        const wizard = document.querySelector('${dialog}');
        const form = wizard.querySelector('form');
        form.querySelector('input[value=commit]').click();
        if (!form.elements.commit_message.closest('.form-field') || form.elements.commit_message.offsetWidth === 0) return false;
        form.elements.commit_message.value = 'Preserva notas da instância';
        wizard.querySelector('button[type=submit]').click();
        return !wizard.open;
    })()`)) throw Error('A confirmação da preservação deve fechar o diálogo antes da resposta.');
    await waitForGuide(`(() => {
        const marker = (${phaseMatches('preserve', 'running')})?.querySelector('.update-progress-marker');
        return window.resumePreservation && !document.querySelector('${dialog}')
            && document.querySelector('${progress}')?.getClientRects().length
            && marker && getComputedStyle(marker, '::before').borderTopStyle === 'solid'
            && ${phaseMatches('pull', 'waiting')} && ${phaseMatches('daemon', 'waiting')} && ${phaseMatches('reload', 'waiting')};
    })()`,
        'Preservar alterações deve ativar só a primeira etapa.');
    await evaluate('window.resumePreservation()');
    await waitForGuide(`document.querySelector('${dialog}[data-update-guide-stage=merge] input[name=merge_message]')`,
        'A preservação não avançou para a confirmação do merge.');
    await waitForGuide(`(() => {
        const preserved = ${phaseMatches('preserve', 'done')};
        return preserved?.querySelector('.update-progress-check')?.getClientRects().length
            && getComputedStyle(preserved.querySelector('[data-update-label]')).textDecorationLine.includes('line-through');
    })()`, 'A etapa concluída de preservação precisa aparecer riscada.');
    const currentMergeMessage = await evaluate(`document.querySelector('${dialog} input[name=merge_message]').value`);
    if (currentMergeMessage !== 'Merge de atualização do Onmyōji') throw new Error('A mensagem padrão de merge deve ser editável.');

    await evaluate(`document.querySelector('${dialog} [data-portal-close-dialog]').click()`);
    await waitFor(`!document.querySelector('${dialog}') && document.activeElement.matches('${trigger}')`,
        'Fechar o assistente não devolveu o foco ao controle de atualização.');
    await evaluate(`document.querySelector('${refresh}').click()`);
    await waitFor(`document.querySelector('${refresh}:enabled') && !document.querySelector('${dialog}')`,
        'Uma nova consulta abriu o assistente mesmo depois de fechá-lo.');
    await evaluate(`document.querySelector('${trigger}').click()`);
    await command('Emulation.setDeviceMetricsOverride', {width: 360, height: 640, deviceScaleFactor: 1, mobile: false});
    const confirmMerge = () => evaluate(`(() => {
        const wizard = document.querySelector('${dialog}');
        wizard.querySelector('input[name=merge_message]').value = 'Integra a atualização de teste';
        wizard.querySelector('button[type=submit]').click();
    })()`);

    const {writeFile} = await import('node:fs/promises');
    await writeFile('instance/tmp/web-ui/update/fixture-fail-pull', '1', 'utf8');
    await confirmMerge();
    await waitForGuide(`(() => {
        const failed = ${phaseMatches('pull', 'failed')};
        return failed?.querySelector('.update-progress-error')?.getClientRects().length
            && failed.querySelector('[data-update-detail]').textContent.includes('O upstream mudou durante a revisão de teste.')
            && ${phaseMatches('daemon', 'waiting')} && ${phaseMatches('reload', 'waiting')} && document.querySelector('${trigger}:enabled');
    })()`,
        'O erro do upstream precisa marcar a etapa que falhou, informar o motivo e liberar uma nova tentativa.');
    await evaluate(`document.querySelector('${refresh}').click()`);
    await waitForGuide(`!document.querySelector('${progress}:not([hidden])') && document.querySelector('${refresh}:enabled')`,
        'Consultar upstream novamente precisa limpar o resultado da tentativa anterior.');

    const originalDocument = await evaluate('performance.timeOrigin');
    const originalStylesheet = await evaluate(`document.querySelector('link[href*="assets/app.css"]').href`);
    await evaluate(`(() => {
        const rememberReloadStep = () => {
            if (${phaseMatches('pull', 'done')} && ${phaseMatches('daemon', 'done')}
                && ${phaseMatches('reload', 'running')}) sessionStorage.setItem('fixtureReloadStep', '1');
        };
        const observer = new MutationObserver(rememberReloadStep);
        observer.observe(document.querySelector('#portal-view'), {attributes: true, childList: true, subtree: true});
    })()`);
    await evaluate(`document.querySelector('${trigger}').click()`);
    await confirmMerge();
    await waitForGuide(`(() => {
        const label = document.querySelector('${trigger}:disabled[aria-busy="true"][data-portal-busy] [data-portal-busy-label]');
        if (label?.innerText !== 'Atualizando…' || !${phaseMatches('pull', 'running')}
            || !${phaseMatches('daemon', 'waiting')} || !${phaseMatches('reload', 'waiting')}
            || document.querySelector('${dialog}') || !document.querySelector('${refresh}:disabled')) return false;
        const text = document.createRange();
        text.selectNodeContents(label);
        return text.getClientRects().length === 1 && getComputedStyle(label, '::before').borderTopStyle === 'solid';
    })()`, 'O botão deve usar o rótulo curto sem quebra enquanto a etapa do upstream roda.');
    await waitForGuide(`(() => {
        const daemon = ${phaseMatches('daemon', 'running')};
        const countdown = daemon?.querySelector('[data-update-countdown]');
        const marker = daemon?.querySelector('.update-progress-marker');
        return window.failedDaemonPoll && daemon?.getAttribute('aria-current') === 'step'
            && daemon.querySelector('[data-update-detail]').textContent.includes('Aguardando a retomada do daemon')
            && marker && getComputedStyle(marker, '::before').borderTopStyle === 'solid'
            && countdown?.textContent.trim() && ${phaseMatches('pull', 'done')}
            && ${phaseMatches('reload', 'waiting')} && !document.querySelector('#portal-notifications [data-portal-notification=error]');
    })()`, 'A perda de comunicação antes de receber a fase do daemon deve mostrar a espera no passo de reinício.');
    await waitForGuide(`performance.timeOrigin > ${originalDocument}
        && document.querySelector('link[href*="assets/app.css"]').href !== ${JSON.stringify(originalStylesheet)}
        && sessionStorage.getItem('fixtureReloadStep') === '1' && !document.querySelector('${progress}:not([hidden])')
        && document.querySelector('${guide}[data-update-guide=current]') &&
        !document.querySelector('.kpi-increase') &&
        [...document.querySelectorAll('#portal-view .summary-grid .kpi-card dd')].every(value => value.textContent.trim() === '2026.12.02.10') &&
        !document.querySelector('${dialog}') && document.querySelector('${trigger}:disabled') && document.querySelector('${refresh}:enabled')`,
        'Depois de retomar o daemon, a interface precisa recarregar os recursos novos e limpar a lista.');
    await waitFor("document.querySelector('[data-update-indicator][data-update-checked]:not([data-update-loading])')",
        'O documento recarregado não verificou a versão instalada.');
    await checkUpdateIndicator('current', '--mint', 'Instância atualizada');
    await openOverview();
    await checkSystemKpi('current', '2026.12.02.10', '2026.12.02.10');

    await writeFile('upstream/onmyoji-daemon/src/onmyoji_daemon/state_layout.py',
        'LAYOUT_VERSION = 2\nSETUP_VERSION = "2026.12.02.8"\n', 'utf8');
    execFileSync('git', ['-c', 'user.name=Teste', '-c', 'user.email=teste@example.invalid',
        'commit', '-qam', 'Publica revisão com versão menor'], {cwd: 'upstream'});
    const pendingLabel = 'Integração do upstream pendente';
    await command('Page.navigate', {url: base + '/?section=git'});
    await waitForGuide(`window.liveUpstreamChecks === 1 && document.querySelector('${trigger}:enabled')
        && document.querySelector('[data-update-indicator][data-update-checked]')?.title === ${JSON.stringify(pendingLabel)}`,
        'O acesso direto à tela não detectou a revisão pendente publicada com o cache recente.');
    await openOverview();
    await checkSystemKpi('available', '2026.12.02.10', '2026.12.02.10', pendingLabel);
    await evaluate(`document.querySelector('${systemKpi} [data-system-update=available]').click()`);
    await waitFor("document.querySelector('#update-guide-trigger:enabled')",
        'O alerta de integração do KPI não abriu a atualização pendente.');
    await openOverview();
    await checkSystemKpi('available', '2026.12.02.10', '2026.12.02.10', pendingLabel);
"""


UPDATE_REVIEW_ERROR_CHECK = r"""
    await command('Page.navigate', {url: base + '/?section=git'});
    const review = '#update-local-changes-review';
    const opener = '#update-local-changes-review-trigger';
    const guide = 'dialog[data-update-guide-dialog][open]';
    await waitFor(`document.readyState === 'complete' && document.querySelector('[data-update-guide=current]')
        && document.querySelector('[data-update-indicator][data-update-checked]:not([data-update-loading])')
        && document.querySelector('${opener}:enabled')`,
        'A revisão local deveria estar disponível mesmo com o upstream integrado.');
    await evaluate(`document.querySelector('${opener}').click()`);
    await waitFor(`document.querySelector('${review}[open] input[name=commit_message]') && !document.querySelector('${guide}')`,
        'Abriu um diálogo de atualização no lugar da revisão local.');
    const previousRevision = await evaluate(`(() => {
        const form = document.querySelector('${review} form');
        form.elements.commit_message.value = 'Publica notas revisadas';
        form.elements.commit_message.dispatchEvent(new Event('input', {bubbles: true}));
        return form.elements.revision.value;
    })()`);
    const {writeFile} = await import('node:fs/promises');
    await writeFile('instance/alteracao-concorrente.txt', 'Nova alteração depois da revisão.\n', 'utf8');
    await evaluate(`(() => {
        const fetchPortal = window.fetch.bind(window);
        window.fetch = (resource, options) => {
            if (options?.body?.get?.('action') !== 'update:publish-local') return fetchPortal(resource, options);
            return new Promise((resolve, reject) => {
                window.resumePublication = () => fetchPortal(resource, options).then(resolve, reject);
            });
        };
    })()`);
    if (!await evaluate(`(() => {
        const dialog = document.querySelector('${review}[open]');
        dialog.querySelector('button[type=submit]').click();
        return !dialog.open;
    })()`)) throw Error('A publicação deve fechar a revisão antes da resposta.');
    await waitFor(`window.resumePublication && !document.querySelector('${review}[open]')
        && document.querySelector('[data-update-progress]:not([hidden]) [data-update-phase=preserve][data-state=running]')`,
        'A publicação pendente deve aparecer na lista de etapas com a revisão fechada.');
    if (!await evaluate(`(() => {
        document.querySelector('${opener}').click();
        return !document.querySelector('${review}[open]');
    })()`)) throw Error('O botão de revisão abriu outro diálogo durante a publicação.');
    await evaluate('window.resumePublication()');
    await waitFor(`(() => {
        const dialog = document.querySelector('${review}[open]');
        const form = dialog?.querySelector('form');
        return form?.elements.revision.value !== '${previousRevision}'
            && form?.elements.commit_message.value === 'Publica notas revisadas'
            && dialog.textContent.includes('alteracao-concorrente.txt')
            && dialog.querySelector('[data-portal-notification=error]')?.textContent.includes('A revisão local ou o destino mudou.')
            && !document.querySelector('${guide}');
    })()`, 'A falha deveria manter a revisão local com os arquivos atualizados e a mensagem de commit.');
    await evaluate(`document.querySelector('${review} [data-portal-close-dialog]').click()`);
    await waitFor(`document.activeElement.matches('${opener}') && !document.querySelector('dialog[open]')`,
        'Fechar a revisão após o erro deve restaurar o foco sem abrir o guia.');

    const {execFileSync} = await import('node:child_process');
    execFileSync('git', ['switch', '--quiet', '-C', 'main', 'next-version'], {cwd: 'upstream'});
    await evaluate("document.querySelector('#update-refresh-button').click()");
    await waitFor("document.querySelector('[data-update-guide=local] #update-guide-trigger:enabled')",
        'O guia não ficou disponível após consultar a atualização pendente.');
    await evaluate("document.querySelector('#update-guide-trigger').click()");
    await waitFor(`document.querySelector('${guide}[data-update-guide-stage=local]')`, 'A atualização não abriu o guia.');
    execFileSync('git', ['update-ref', 'refs/remotes/upstream/main', 'HEAD'], {cwd: 'instance'});
    await writeFile('instance/alteracao-durante-guia.txt', 'A revisão mudou durante o guia.\n', 'utf8');
    await evaluate(`(() => {
        const dialog = document.querySelector('${guide}');
        dialog.querySelector('input[value=commit]').click();
        dialog.querySelector('button[type=submit]').click();
    })()`);
    await waitFor(`document.querySelector('[data-update-guide=current] #update-guide-trigger:disabled') && !document.querySelector('${guide}')
        && document.querySelector('#portal-notifications [data-portal-notification=error]')?.textContent.includes('A revisão local mudou.')`,
        'O erro não deveria reabrir um guia sem atualização disponível.');

    await evaluate("document.querySelector('#update-refresh-button').click()");
    await waitFor("document.querySelector('[data-update-guide=local] #update-guide-trigger:enabled')",
        'A nova consulta não disponibilizou a revisão para preservar as alterações.');
    await evaluate("document.querySelector('#update-guide-trigger').click()");
    await waitFor(`document.querySelector('${guide}[data-update-guide-stage=local]')`, 'O guia não abriu após a nova consulta.');
    await evaluate(`(() => {
        const dialog = document.querySelector('${guide}');
        dialog.querySelector('input[value=stash]').click();
        dialog.querySelector('button[type=submit]').click();
    })()`);
    await waitFor(`document.querySelector('${guide}[data-update-guide-stage=merge] input[name=merge_message]')`,
        'Preservar com sucesso deveria continuar no mesmo guia com a confirmação do merge.');
"""


def run_update_panel_check(tmp_path: Path, scenario: str, *, include_origin: bool = False,
                           initial_daemon_version: str = "2026.12.02.9") -> None:
    php = shutil.which("php")
    if not php or not shutil.which("git"):
        pytest.skip("PHP CLI e Git são necessários.")

    def git(cwd: Path, *args: str) -> str:
        return subprocess.check_output(
            ["git", "-c", "core.autocrlf=false", "-c", "user.name=Teste", "-c", "user.email=teste@example.invalid", *args],
            cwd=cwd, encoding="utf-8",
        ).strip()

    upstream = tmp_path / "upstream"
    upstream.mkdir()
    shutil.copytree(ROOT / "webui", upstream / "webui")
    # A integração real do worker e a recuperação do daemon têm uma suíte HTTP própria.
    (upstream / "webui/update_worker.php").write_text(UPDATE_GUIDE_WORKER, encoding="utf-8")
    (upstream / "webui/daemon_status.py").write_text(
        'print(\'{"running": true, "mode": "process", "version": "' + initial_daemon_version + '", '
        '"reachable": true, "linked": true, "active": true, "installed": true, '
        '"installed_version": "2026.12.02.9", "pid": 1000}\')\n', encoding="utf-8",
    )
    (upstream / ".gitignore").write_text("/configs/\n/state/\n/tmp/\n", encoding="utf-8")
    notes = upstream / "notas.txt"
    notes.write_text("Notas originais.\n", encoding="utf-8")
    layout = upstream / "onmyoji-daemon/src/onmyoji_daemon/state_layout.py"
    layout.parent.mkdir(parents=True)
    layout.write_text('LAYOUT_VERSION = 2\nSETUP_VERSION = "2026.12.02.9"\n', encoding="utf-8")
    git(upstream, "init", "-b", "main")
    git(upstream, "add", ".")
    git(upstream, "commit", "-qm", "Publica a versão inicial")
    instance = tmp_path / "instance"
    git(tmp_path, "clone", "--origin", "upstream", "--quiet", str(upstream), str(instance))
    git(instance, "config", "user.name", "Teste")
    git(instance, "config", "user.email", "teste@example.invalid")
    initial = git(instance, "rev-parse", "HEAD")
    if include_origin:
        origin = tmp_path / "origin"
        git(tmp_path, "init", "--bare", str(origin))
        git(instance, "remote", "add", "origin", str(origin))
    git(upstream, "switch", "--quiet", "-c", "next-version")
    layout.write_text('LAYOUT_VERSION = 2\nSETUP_VERSION = "2026.12.02.10"\n', encoding="utf-8")
    (upstream / "webui/daemon_status.py").write_text(
        'print(\'{"running": true, "mode": "process", "version": "2026.12.02.10", '
        '"reachable": true, "linked": true, "active": true, "installed": true, '
        '"installed_version": "2026.12.02.10", "pid": 1001}\')\n', encoding="utf-8",
    )
    with (upstream / "webui/public/assets/app.css").open("a", encoding="utf-8", newline="\n") as stylesheet:
        stylesheet.write("\n/* Estilo publicado com a versão .10 no teste. */\n")
    git(upstream, "commit", "-qam", "Publica a próxima versão")
    local_notes = instance / notes.name
    local_notes.write_text("Notas da instância.\n", encoding="utf-8")
    config = instance / "configs/onmyoji-system.toml"
    config.parent.mkdir()
    config.write_text(f'schema_version = 2\n[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n', encoding="utf-8")
    daemon_endpoint = instance / "state/daemon/runtime/endpoint.json"
    daemon_endpoint.parent.mkdir(parents=True)
    daemon_endpoint.write_text("{}", encoding="utf-8")
    cache = instance / "tmp/web-ui/update/check.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps({"time": int(time.time()), "ok": True}), encoding="utf-8")
    create_admin(php, instance)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    base = f"http://{address}"
    environment = {key: value for key, value in os.environ.items() if key != "ONMYOJI_WEBUI_PROXY_TOKEN"}
    client, cookies = new_browser()
    with subprocess.Popen(
        [php, "-S", address, "-t", "webui/public"], cwd=instance, env=environment,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ) as server:
        try:
            sign_in(client, base, server=server)
            try:
                run_browser_check(tmp_path, base, cookies, scenario)
            except AssertionError as failure:
                job_file = cache.with_name("job.json")
                job = job_file.read_text(encoding="utf-8") if job_file.is_file() else "Nenhum trabalho de atualização registrado."
                raise AssertionError(f"{failure}\n{job}") from None
            if include_origin:
                assert git(instance, "rev-parse", "HEAD") == initial
                assert git(origin, "for-each-ref", "refs/heads") == ""
            else:
                assert git(instance, "log", "-1", "--format=%s") == "Integra a atualização de teste"
                assert git(instance, "log", "-1", "--format=%s", "--", notes.name) == "Preserva notas da instância"
        finally:
            server.terminate()


def test_portal_update_guide_keeps_controls_and_advances_context(tmp_path: Path) -> None:
    run_update_panel_check(tmp_path, UPDATE_GUIDE_CHECK, initial_daemon_version="2026.12.02.7")


def test_portal_review_remains_open_after_publication_error(tmp_path: Path) -> None:
    run_update_panel_check(tmp_path, UPDATE_REVIEW_ERROR_CHECK, include_origin=True)
