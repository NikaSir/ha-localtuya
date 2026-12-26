"""Offline regression tests of production functions with a mocked HA boundary.

No network, Home Assistant installation, device credentials or real devices.
The AST loader runs the real implementation, isolating imported HA interfaces.
"""
from __future__ import annotations

import ast
import asyncio
import copy
import json
import logging
from collections.abc import Mapping
import runpy
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

ROOT = Path(__file__).resolve().parents[1] / 'custom_components' / 'localtuya'
CONST = {k: v for k, v in runpy.run_path(str(ROOT / 'const.py')).items() if k.isupper()}
for name in ('client_id','client_secret','device_id','devices','entities','friendly_name','host','id','name','platform','region','scan_interval','username'):
    CONST['CONF_'+name.upper()] = name
CONST.update(PLATFORM_TO_ADD='platform_to_add', NO_ADDITIONAL_ENTITIES='no_additional_entities', SELECTED_DEVICE='selected_device', CUSTOM_DEVICE='...', CLOUD_DEVICES='cloud_devices', DEVICE_CONFIG='device_config', DEVICE_CLOUD_INFO='device_cloud_info')
OLD = 'A' * 16  # synthetic fixture, not a credential
NEW = 'B' * 16
ID = 'test-device'


def load_nodes(file, names, extras=None):
    tree = ast.parse((ROOT / file).read_text())
    nodes = [node for node in tree.body if getattr(node, 'name', None) in names]
    scope = {**CONST, 'copy':copy, 'Mapping':Mapping, 'CLEARABLE_SWITCH_DPS':{'current','current_consumption','voltage'}, 'deepcopy':copy.deepcopy, 'time':time, 'asyncio':asyncio, '_LOGGER':logging.getLogger('test'), 'Any':object, 'ConfigEntry':object, 'HomeAssistant':object, 'DeviceEntry':object, **(extras or {})}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(ROOT/file), 'exec'), scope)
    return scope


class OptionsFlow:
    def async_show_form(self, **kw): return {'type':'form', **kw}
    def async_abort(self, **kw): return {'type':'abort', **kw}
    def async_create_entry(self, **kw): return {'type':'create_entry', **kw}
    @property
    def config_entry(self): return self._config_entry


class Registry:
    def __init__(self):
        self.entries = [SimpleNamespace(unique_id=f'local_{ID}_{dp}', entity_id=f'switch.keep_{dp}', disabled_by='user' if dp==3 else None) for dp in [2,3]]
        self.removed=[]
    def async_remove(self, e): self.removed.append(e)


def field_schema(*_args, **_kw):
    return SimpleNamespace(schema={SimpleNamespace: None})


def fake_platform_schema(*_args, **_kw):
    return SimpleNamespace(schema={k:None for k in ['friendly_name','current','restore_on_reconnect','is_passive_entity']})


def fixture(cloud_key=NEW):
    dev={'device_id':ID,'friendly_name':'Fixture','host':'192.0.2.1','local_key':OLD,'protocol_version':'3.4','enable_debug':False,'product_key':'fixture-model','dps_strings':['2 (value: False)','3 (value: True)','4 (value: 10)'],'entities':[{'id':2,'platform':'switch','friendly_name':'Keep switch','current':2,'is_passive_entity':False,'restore_on_reconnect':False, 'custom_metadata':'untouched'}, {'id':3,'platform':'binary_sensor','friendly_name':'Keep contact','state_on':'True','state_off':'False'}]}
    entry=SimpleNamespace(entry_id='fixture-entry',data={'devices':{ID:copy.deepcopy(dev)},'no_cloud':False,'client_id':'fake-client','client_secret':'fake-secret','user_id':'fake-user'})
    cloud=SimpleNamespace(device_list={ID:{'local_key':cloud_key,'product_name':'Fixture','nested':{'access_token':'synthetic-token'}}},async_get_devices_list=AsyncMock(return_value='ok'))
    mgr=Mock()
    def update_entry(target, *, data, **kw): target.data=data; return True
    mgr.async_update_entry.side_effect=update_entry
    hass=SimpleNamespace(data={'localtuya':{'cloud_data':cloud}},config_entries=mgr)
    return dev,entry,cloud,hass


def flow_fixture():
    dev,entry,cloud,hass=fixture(); registry=Registry()
    extras={'config_entries':SimpleNamespace(OptionsFlow=OptionsFlow),'schema_defaults':lambda schema,*args,**kw:kw,'options_schema':lambda entities: {},'DEVICE_SCHEMA':{},'platform_schema':fake_platform_schema,'strip_dps_values':lambda data,dps:{k:(int(v.split(' ')[0]) if v in dps else v) for k,v in data.items()},'er':SimpleNamespace(async_get=lambda _:registry,async_entries_for_config_entry=lambda r,_:r.entries),'validate_input':AsyncMock(return_value=[]),'CannotConnect':ConnectionError,'InvalidAuth':ValueError,'EmptyDpsList':RuntimeError,'PICK_ENTITY_SCHEMA':SimpleNamespace(extend=lambda _:{}),'vol':SimpleNamespace(Required=lambda *a,**kw:a[0]),'valid_local_key':lambda k:isinstance(k,str) and len(k)==16,'async_probe_local_key':AsyncMock(return_value=True), 'UNSET_DP':'Not configured (clear DP)', 'KEEP_DP':'Keep existing DP (not in cached list)'}
    names=['LocalTuyaOptionsFlowHandler','gen_dps_strings','strip_dps_values']
    # Load production helpers as they are introduced by the patch.
    candidates={'replace_device_config','build_device_config','merge_entity_config','selected_entity_ids','valid_local_key'}
    names+=list(candidates)
    scope=load_nodes('config_flow.py',names,extras)
    f=scope['LocalTuyaOptionsFlowHandler'](entry); f.hass=hass
    f.probe = scope['async_probe_local_key']
    return f,dev,entry,cloud,hass,registry


def device_submit(dev, **changes):
    return {'friendly_name':dev['friendly_name'],'host':dev['host'],'local_key':'','protocol_version':dev['protocol_version'],'enable_debug':False,'entities':[f"{e['id']}: {e['friendly_name']}" for e in dev['entities']],'add_entities':False,**changes}


class RegressionTests(unittest.IsolatedAsyncioTestCase):
    async def test_edit_preserves_registry_and_key(self):
        f,dev,entry,cloud,hass,registry=flow_fixture()
        await f.async_step_edit_device({'selected_device':ID})
        await f.async_step_configure_device(device_submit(dev))
        await f.async_step_configure_entity({'friendly_name':'Keep switch','restore_on_reconnect':False,'is_passive_entity':False})
        await f.async_step_configure_entity({'friendly_name':'Keep contact','state_on':'True','state_off':'False'})
        self.assertEqual(registry.removed,[])
        actual=entry.data['devices'][ID]; self.assertEqual(actual['local_key'],OLD)
        self.assertEqual(actual['product_key'],'fixture-model')
        self.assertEqual([x['id'] for x in actual['entities']],[2,3])
        self.assertEqual(actual['entities'][0]['custom_metadata'],'untouched')
        self.assertEqual(actual['entities'][0]['current'],2)
        self.assertEqual(registry.entries[1].disabled_by,'user')

    async def test_dialog_does_not_substitute_cloud_key(self):
        f,dev,entry,cloud,hass,registry=flow_fixture()
        result=await f.async_step_edit_device({'selected_device':ID})
        self.assertNotEqual(result['data_schema']['local_key'],NEW)
        self.assertNotEqual(result['data_schema']['local_key'],OLD)
        self.assertEqual(entry.data['devices'][ID]['local_key'],OLD)

    async def test_dialog_default_selected_entities_is_names(self):
        f,dev,entry,cloud,hass,registry=flow_fixture()
        result=await f.async_step_edit_device({'selected_device':ID})
        self.assertEqual(result['data_schema']['entities'], ['2: Keep switch','3: Keep contact'])

    async def test_keep_existing_dp_not_in_cached_list(self):
        f,dev,entry,cloud,hass,registry=flow_fixture()
        entry.data['devices'][ID]['entities'][0]['current']=99
        await f.async_step_edit_device({'selected_device':ID})
        await f.async_step_configure_device(device_submit(dev))
        await self.finish_edit(f,current='Keep existing DP (not in cached list)')
        self.assertEqual(entry.data['devices'][ID]['entities'][0]['current'],99)

    async def test_config_diagnostics_do_not_mutate_cloud_cache(self):
        dev,entry,cloud,hass=fixture(); original=copy.deepcopy(cloud.device_list)
        names=['async_get_config_entry_diagnostics','async_get_device_diagnostics','_redacted_copy']
        scope=load_nodes('diagnostics.py',names,{'SENSITIVE_KEYS':{'local_key','client_id','client_secret','user_id','access_token'}})
        result=await scope['async_get_config_entry_diagnostics'](hass,entry)
        self.assertEqual(cloud.device_list,original)
        self.assertNotIn(NEW,json.dumps(result))
        self.assertNotIn(OLD,json.dumps(result))
        self.assertEqual(entry.data['devices'][ID]['local_key'],OLD)

    async def test_invalid_key_cache_does_not_overwrite(self):
        dev,entry,cloud,hass=fixture('abc...xyz')
        scope=load_nodes('common.py',[],{})
        tree=ast.parse((ROOT/'common.py').read_text()); klass=next(x for x in tree.body if isinstance(x,ast.ClassDef) and x.name=='TuyaDevice')
        meth=next(x for x in klass.body if getattr(x,'name','')=='update_local_key'); exec(compile(ast.Module(body=[meth],type_ignores=[]),str(ROOT/'common.py'),'exec'),scope)
        scope.update(valid_local_key=lambda k:isinstance(k,str) and len(k)==16,async_probe_local_key=AsyncMock(return_value=False))
        self_obj=SimpleNamespace(_hass=hass,_config_entry=entry,_dev_config_entry=dev,_local_key=OLD,info=Mock(),warning=Mock())
        await scope['update_local_key'](self_obj)
        self.assertEqual(entry.data['devices'][ID]['local_key'],OLD)
        self.assertEqual(self_obj._local_key,OLD)
        hass.config_entries.async_update_entry.assert_not_called()

    async def finish_edit(self, f, **switch):
        await f.async_step_configure_entity({'friendly_name':'Keep switch', **switch})
        return await f.async_step_configure_entity({'friendly_name':'Keep contact'})

    async def test_cancel_add_only_is_read_only(self):
        f,dev,entry,cloud,hass,registry=flow_fixture()
        before=copy.deepcopy(entry.data)
        await f.async_step_edit_device({'selected_device':ID})
        await f.async_step_configure_device(device_submit(dev,add_entities=True))
        await f.async_step_pick_entity_type({'platform_to_add':'sensor'})
        await f.async_step_configure_entity({'id':'4 (value: 10)','friendly_name':'New'})
        # The only free DP triggers automatic completion; add another free DP first
        # in the dedicated cancellation fixture below.
        self.assertEqual(len(entry.data['devices'][ID]['entities']),3)
        f,dev,entry,cloud,hass,registry=flow_fixture()
        entry.data['devices'][ID]['dps_strings'].append('5 (value: 0)')
        before=copy.deepcopy(entry.data)
        await f.async_step_edit_device({'selected_device':ID})
        await f.async_step_configure_device(device_submit(dev,add_entities=True))
        await f.async_step_pick_entity_type({'platform_to_add':'sensor'})
        await f.async_step_configure_entity({'id':'4 (value: 10)','friendly_name':'New'})
        self.assertEqual(entry.data,before)
        hass.config_entries.async_update_entry.assert_not_called()

    async def test_add_only_keeps_existing(self):
        f,dev,entry,cloud,hass,registry=flow_fixture()
        old=copy.deepcopy(entry.data['devices'][ID])
        await f.async_step_edit_device({'selected_device':ID})
        await f.async_step_configure_device(device_submit(dev,add_entities=True))
        await f.async_step_pick_entity_type({'platform_to_add':'sensor'})
        result=await f.async_step_configure_entity({'id':'4 (value: 10)','friendly_name':'New'})
        self.assertEqual(result['type'],'create_entry')
        actual=entry.data['devices'][ID]
        self.assertEqual(actual['entities'][:2],old['entities'])
        self.assertEqual(actual['entities'][2]['id'],4)
        self.assertEqual(actual['local_key'],OLD)
        self.assertEqual(registry.removed,[])

    async def test_deselection_blocked(self):
        f,dev,entry,cloud,hass,registry=flow_fixture()
        await f.async_step_edit_device({'selected_device':ID})
        result=await f.async_step_configure_device(device_submit(dev,entities=['2: Keep switch']))
        self.assertEqual(result['reason'],'safe_edit_keep_entities')
        hass.config_entries.async_update_entry.assert_not_called()
        f.probe.assert_not_called()

    async def test_conflict_blocks_commit(self):
        f,dev,entry,cloud,hass,registry=flow_fixture()
        await f.async_step_edit_device({'selected_device':ID})
        await f.async_step_configure_device(device_submit(dev))
        entry.data['devices'][ID]['host']='192.0.2.2'
        result=await self.finish_edit(f)
        self.assertEqual(result['reason'],'device_config_changed')
        self.assertEqual(entry.data['devices'][ID]['host'],'192.0.2.2')
        hass.config_entries.async_update_entry.assert_not_called()

    async def test_explicit_clearing_keeps_metadata(self):
        f,dev,entry,cloud,hass,registry=flow_fixture()
        await f.async_step_edit_device({'selected_device':ID})
        await f.async_step_configure_device(device_submit(dev))
        await self.finish_edit(f,current='Not configured (clear DP)')
        actual=entry.data['devices'][ID]['entities'][0]
        self.assertNotIn('current',actual)
        self.assertEqual(actual['custom_metadata'],'untouched')

    async def test_failed_probe_keeps_key(self):
        f,dev,entry,cloud,hass,registry=flow_fixture()
        f.probe.return_value=False
        await f.async_step_edit_device({'selected_device':ID})
        result=await f.async_step_configure_device(device_submit(dev,local_key=NEW))
        self.assertEqual(result['errors']['base'],'invalid_auth')
        self.assertEqual(entry.data['devices'][ID]['local_key'],OLD)
        hass.config_entries.async_update_entry.assert_not_called()

    async def test_verified_explicit_key_change(self):
        f,dev,entry,cloud,hass,registry=flow_fixture()
        await f.async_step_edit_device({'selected_device':ID})
        await f.async_step_configure_device(device_submit(dev,local_key=NEW))
        f.probe.assert_awaited_once_with(dev['host'],ID,NEW,dev['protocol_version'])
        await self.finish_edit(f)
        self.assertEqual(entry.data['devices'][ID]['local_key'],NEW)
        self.assertEqual(registry.removed,[])

    async def test_device_diagnostics_are_redacted_and_independent(self):
        dev,entry,cloud,hass=fixture()
        scope=load_nodes('diagnostics.py',['async_get_device_diagnostics','_redacted_copy'],{'SENSITIVE_KEYS':{'local_key','client_id','client_secret','user_id','access_token'}})
        original=copy.deepcopy(cloud.device_list)
        result=await scope['async_get_device_diagnostics'](hass,entry,SimpleNamespace(identifiers={('localtuya','local_'+ID)}))
        self.assertNotIn(NEW,json.dumps(result)); self.assertNotIn(OLD,json.dumps(result))
        self.assertNotIn('synthetic-token',json.dumps(result))
        result['device_cloud_info']['nested']['access_token']='other'
        self.assertEqual(cloud.device_list,original)

    async def test_probe_only_reads_and_closes(self):
        interface=SimpleNamespace(status=AsyncMock(return_value={'2':True}),close=AsyncMock(),set_dp=AsyncMock(), reset=AsyncMock())
        api=SimpleNamespace(connect=AsyncMock(return_value=interface))
        scope=load_nodes('key_safety.py',['valid_local_key','async_probe_local_key'],{'pytuya':api})
        valid=scope['valid_local_key']; probe=scope['async_probe_local_key']
        self.assertTrue(valid(OLD)); self.assertFalse(valid('abc...xyz')); self.assertFalse(valid('я'*16))
        self.assertTrue(await probe('192.0.2.1',ID,OLD,'3.4'))
        interface.status.assert_awaited_once(); interface.close.assert_awaited_once()
        interface.set_dp.assert_not_called(); interface.reset.assert_not_called()
        interface.status.return_value={}
        self.assertFalse(await probe('192.0.2.1',ID,OLD,'3.4'))
        interface.status.side_effect=ValueError('bad response')
        self.assertFalse(await probe('192.0.2.1',ID,OLD,'3.4'))
        self.assertEqual(interface.close.await_count,3)
        self.assertFalse(await probe('192.0.2.1',ID,'abc...xyz','3.4'))
        self.assertEqual(api.connect.await_count,3)


if __name__=='__main__': unittest.main()
