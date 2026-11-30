"""Run in a Home Assistant container with simulated readings and services."""

import asyncio
from pathlib import Path
import tempfile

import yaml
from homeassistant import loader
from homeassistant.bootstrap import async_load_base_functionality
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import HomeAssistant
from homeassistant.helpers import template
from homeassistant.setup import async_setup_component

ROOT = Path(__file__).resolve().parents[1]
LOWER = 'input_number.calefaccion_temporada_temperatura_activar'
UPPER = 'input_number.calefaccion_temporada_temperatura_desactivar'
SEASON = 'input_boolean.calefaccion_temporada_activo'
VALID = 'binary_sensor.calefaccion_umbrales_validos'
MEAN = 'sensor.calefaccion_temperatura_media_casa_24h'
MANUAL_ABSENCE = 'input_boolean.calefaccion_ausente_manual'
FUNCTION_MODE = 'input_select.calefaccion_funcionamiento'


async def manual_absence_runtime(package):
    """Exercise real template schemas, helper restoration and individual triggers."""
    arrival = yaml.safe_load((ROOT / 'config/automations/calefaccion_cancelar_ausente_al_llegar.yaml').read_text(encoding='utf-8'))
    # Controlled household; production membership wiring is checked in test_heating.
    members = ['person.test_stays_home', 'person.test_recovery',
               'person.test_discovery', 'person.test_arrival']
    arrival[0]['triggers'][0]['entity_id'] = members
    config = {
        'input_boolean': package['input_boolean'],
        'input_number': package['input_number'],
        'input_select': package['input_select'],
        'template': package['template'],
        'automation': arrival,
    }
    with tempfile.TemporaryDirectory() as directory:
        async def setup():
            hass = HomeAssistant(directory)
            loader.async_setup(hass)
            hass.config_entries = ConfigEntries(hass, {})
            assert await async_load_base_functionality(hass)
            # One member remains home, simulating a stuck tracker.
            for member in members:
                hass.states.async_set(member, 'home' if member == members[0] else 'not_home')
            hass.states.async_set('group.familia', 'home', {'entity_id': members})
            hass.states.async_set('switch.holiday', 'off')
            hass.states.async_set('schedule.calefaccion', 'on', {'perfil': 'confort'})
            hass.states.async_set('climate.recibidor_termostato', 'heat',
                                  {'current_temperature': 19, 'temperature': 20})
            hass.states.async_set('sensor.recibidor_temperatura', '19')
            hass.states.async_set('sensor.confort_temperatura_media_casa', '19')
            hass.states.async_set(MEAN, '18')
            for domain in ['input_boolean', 'input_number', 'input_select', 'template', 'automation']:
                assert await async_setup_component(hass, domain, config), domain
            await hass.async_start()
            await hass.async_block_till_done()
            return hass

        hass = await setup()
        try:
            async def call(domain, service, **data):
                await hass.services.async_call(domain, service, data, blocking=True)
                await hass.async_block_till_done()

            async def change(entity, state, attributes=None):
                hass.states.async_set(entity, state, attributes)
                await hass.async_block_till_done()

            assert hass.states.is_state(MANUAL_ABSENCE, 'off'), 'New manual absence starts off'
            for entity, value in [(LOWER, 18.5), (UPPER, 20),
                                  ('input_number.calefaccion_temperatura_ausente', 14),
                                  ('input_number.calefaccion_temperatura_manual', 18),
                                  ('input_number.calefaccion_temperatura_confort', 19)]:
                await call('input_number', 'set_value', entity_id=entity, value=value)
            await call('input_boolean', 'turn_on', entity_id=SEASON)
            await call('input_select', 'select_option', entity_id=FUNCTION_MODE, option='heat')
            assert hass.states.is_state('sensor.calefaccion_estado', 'manual')
            await call('input_boolean', 'turn_on', entity_id=MANUAL_ABSENCE)
            assert hass.states.is_state('sensor.calefaccion_estado', 'ausente'), 'Override stale home immediately'
            assert float(hass.states.get('sensor.calefaccion_temperatura_objetivo').state) == 14
            assert hass.states.is_state('sensor.calefaccion_actividad', 'Calentando'), 'Text sensor schema must load'

            await change(members[0], 'home', {'friendly_name': 'Updated name'})
            assert hass.states.is_state(MANUAL_ABSENCE, 'on'), 'Home attribute change is not arrival'
            for state in ['unavailable', 'unknown']:
                await change(members[1], state)
                await change(members[1], 'home')
                assert hass.states.is_state(MANUAL_ABSENCE, 'on'), 'Recovery is not arrival'
            hass.states.async_remove(members[2])
            await hass.async_block_till_done()
            await change(members[2], 'home')
            assert hass.states.is_state(MANUAL_ABSENCE, 'on'), 'Initial discovery is not arrival'

            await change(members[3], 'home')
            assert hass.states.is_state(MANUAL_ABSENCE, 'off'), 'Individual return clears override despite stale group'
            assert hass.states.is_state(FUNCTION_MODE, 'auto'), 'Arrival must select auto, not previous manual mode'
            assert hass.states.is_state('sensor.calefaccion_estado', 'confort')
            assert float(hass.states.get('sensor.calefaccion_temperatura_objetivo').state) == 19
            assert hass.states.is_state('group.familia', 'home')

            # Without a manual override, arrivals must not change manual/off modes.
            await call('input_select', 'select_option', entity_id=FUNCTION_MODE, option='off')
            await change(members[2], 'not_home')
            await change(members[2], 'home')
            assert hass.states.is_state(FUNCTION_MODE, 'off')
            await call('input_boolean', 'turn_on', entity_id=MANUAL_ABSENCE)
            assert hass.states.is_state('sensor.calefaccion_estado', 'apagado')
            await change(members[1], 'Trabajo')
            await change(members[1], 'home')
            assert hass.states.is_state(MANUAL_ABSENCE, 'off'), 'Return from named zone counts'
            assert hass.states.is_state(FUNCTION_MODE, 'auto')

            await call('input_boolean', 'turn_on', entity_id=MANUAL_ABSENCE)
            await change('switch.holiday', 'on')
            assert hass.states.is_state('sensor.calefaccion_estado', 'vacaciones')
            await change('switch.holiday', 'off')
            assert hass.states.is_state('sensor.calefaccion_estado', 'ausente')
        finally:
            await hass.async_stop()

        hass = await setup()
        try:
            assert hass.states.is_state(MANUAL_ABSENCE, 'on'), 'Manual absence must survive restart'
            assert hass.states.is_state('sensor.calefaccion_estado', 'ausente')
        finally:
            await hass.async_stop()
    print('Heating runtime: manual absence, individual arrivals, priorities, schemas and restoration OK')


async def run():
    package = yaml.safe_load((ROOT / 'config/packages/calefaccion.yaml').read_text(encoding='utf-8'))
    validation = next(s for s in package['template'][0]['binary_sensor']
                      if s.get('unique_id') == 'calefaccion_umbrales_validos')
    automations = []
    for filename in ['calefaccion_recibidor_encender_por_temperatura_media',
                     'calefaccion_recibidor_apagar_por_temperatura_media']:
        automations.extend(yaml.safe_load((ROOT / f'config/automations/{filename}.yaml').read_text(encoding='utf-8')))
    config = {
        'input_boolean': {SEASON.split('.')[1]: package['input_boolean'][SEASON.split('.')[1]]},
        'input_number': package['input_number'],
        'template': [{'binary_sensor': [validation]}],
        'automation': automations,
    }
    with tempfile.TemporaryDirectory() as directory:
        async def setup():
            hass = HomeAssistant(directory)
            loader.async_setup(hass)
            hass.config_entries = ConfigEntries(hass, {})
            assert await async_load_base_functionality(hass)

            async def fake_service(call):
                pass

            hass.services.async_register('notify', 'send_message', fake_service)
            hass.services.async_register('logbook', 'log', fake_service)
            hass.states.async_set(MEAN, '19')
            for domain in ['input_boolean', 'input_number', 'template', 'automation']:
                assert await async_setup_component(hass, domain, config), domain
            await hass.async_start()
            await hass.async_block_till_done()
            return hass

        hass = await setup()
        try:
            for entity in [LOWER, UPPER]:
                minimum = package['input_number'][entity.split('.')[1]]['min']
                assert float(hass.states.get(entity).state) == minimum, 'New helper starts at configured minimum'
            lower = float(hass.states.get(LOWER).state)
            upper = float(hass.states.get(UPPER).state)
            assert hass.states.is_state(VALID, 'on' if lower < upper else 'off')

            async def set_number(entity, value):
                await hass.services.async_call('input_number', 'set_value',
                                               {'entity_id': entity, 'value': value}, blocking=True)
                await hass.async_block_till_done()

            # Configure the upper boundary first, then raise the lower boundary.
            # A threshold edit must evaluate an unchanged mean immediately.
            await set_number(UPPER, 20)
            await set_number(LOWER, 19.5)
            assert hass.states.is_state(SEASON, 'on'), 'Threshold edit must enable season'
            await set_number(UPPER, 19.4)
            assert hass.states.is_state(VALID, 'off'), 'Inverted thresholds must be invalid'
            assert hass.states.is_state(SEASON, 'on'), 'Invalid range must preserve season'
            await set_number(UPPER, 22)
            assert hass.states.is_state(VALID, 'on'), 'Corrected range must recover'
            hass.states.async_set(MEAN, '22.1')
            await hass.async_block_till_done()
            assert hass.states.is_state(SEASON, 'off'), 'Crossing edited upper threshold must disable season'
            hass.states.async_set(MEAN, '19.5')
            await hass.async_block_till_done()
            assert hass.states.is_state(SEASON, 'off'), 'Equality must preserve season'
            hass.states.async_set(MEAN, '19.4')
            await hass.async_block_till_done()
            assert hass.states.is_state(SEASON, 'on'), 'Crossing edited lower threshold must enable season'
            dashboard = yaml.safe_load((ROOT / 'config/dashboards/climatizacion.yaml').read_text(encoding='utf-8'))
            view = next(v for v in dashboard['views'] if v['path'] == 'calefaccion')
            for card in view['cards']:
                if card['type'] == 'markdown':
                    template.Template(card['content'], hass).async_render(parse_result=False)
        finally:
            await hass.async_stop()

        # Reuse storage with a new HA instance to exercise helper restoration.
        hass = await setup()
        try:
            assert float(hass.states.get(LOWER).state) == 19.5, 'Lower threshold must persist'
            assert float(hass.states.get(UPPER).state) == 22, 'Upper threshold must persist'
        finally:
            await hass.async_stop()
        print('Heating runtime: defaults, edits, invalid range, crossings, dashboard and restoration OK')
    await manual_absence_runtime(package)


if __name__ == '__main__':
    asyncio.run(run())
