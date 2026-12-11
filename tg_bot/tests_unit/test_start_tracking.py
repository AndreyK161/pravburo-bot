"""Isolated tests: no .env database connection or Telegram calls."""
import asyncio
import json
import unittest
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4
from unittest.mock import AsyncMock, MagicMock, patch

import database
import start_events
from marketing_links import resolve_marketing_start


@asynccontextmanager
async def acquired(conn):
    yield conn


def pool_for(conn):
    pool = MagicMock()
    pool.acquire.side_effect = lambda: acquired(conn)
    return pool


def response_session(status=200, result=None, failure=None):
    response = MagicMock(status=status)
    response.json = AsyncMock(return_value=result)
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=response, side_effect=failure)
    cm.__aexit__ = AsyncMock(return_value=False)
    session = MagicMock()
    session.post.return_value = cm
    return session


class StartDeliveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.row = dict(id=uuid4(), bot_id=123, analytics_id=uuid4(), occurred_at=self.now,
            raw_payload='click_'+'a'*32, attribution=json.dumps({'utm_source':'youtube-stas'}),
            is_new_user=False, attempts=0)
        self.conn = MagicMock()
        self.conn.fetchval = AsyncMock(side_effect=[self.now, 1])
        self.conn.fetch = AsyncMock(return_value=[self.row])
        self.conn.execute = AsyncMock()
        self.pool = patch.object(database, 'DB_POOL', pool_for(self.conn)); self.pool.start()
        self.token = patch.object(start_events, 'MARKETING_EVENTS_TOKEN', 'test-secret'); self.token.start()

    def tearDown(self):
        self.pool.stop(); self.token.stop()

    async def test_acknowledged_event_is_marked_delivered_and_uses_pseudonym(self):
        session = response_session(result={'accepted_ids':[str(self.row['id'])]})
        self.assertTrue(await start_events.sync_once(session, 123))
        body = session.post.call_args.kwargs['json']
        self.assertEqual(body['pending_events'],1)
        event = body['events'][0]
        self.assertEqual(event['visitor_key'],str(self.row['analytics_id']))
        self.assertNotIn('chat_id',event); self.assertNotIn('user_id',event)
        self.assertIn('delivered_at=now()', self.conn.execute.call_args.args[0])
        self.assertFalse(session.post.call_args.kwargs['allow_redirects'])

    async def test_failed_connection_keeps_event_and_schedules_retry(self):
        session = response_session(failure=TimeoutError())
        with self.assertLogs('start_events',level='WARNING'):
            self.assertFalse(await start_events.sync_once(session, 123))
        sql, event_id, seconds = self.conn.execute.call_args.args
        self.assertIn('attempts=attempts+1',sql)
        self.assertEqual(event_id,self.row['id']); self.assertEqual(seconds,15)
        self.assertNotIn('delivered_at=now()',sql)

    async def test_partial_or_wrong_ack_never_discards_events(self):
        for result in ({'accepted_ids':[]},{'accepted_ids':[str(uuid4())]},{}):
            self.conn.fetchval.side_effect=[self.now,1]
            self.conn.execute.reset_mock()
            with self.assertLogs('start_events',level='WARNING'):
                self.assertFalse(await start_events.sync_once(response_session(result=result), 123))
            self.assertIn('attempts=attempts+1',self.conn.execute.call_args.args[0])

    async def test_http_failure_does_not_log_secret_or_response(self):
        with self.assertLogs('start_events',level='WARNING') as logs:
            self.assertFalse(await start_events.sync_once(response_session(status=401), 123))
        self.assertNotIn('test-secret',' '.join(logs.output))
        self.assertNotIn(self.row['raw_payload'],' '.join(logs.output))

    async def test_empty_batch_still_reports_backlog_waiting_for_retry(self):
        self.conn.fetch.return_value=[]
        self.conn.fetchval.side_effect=[self.now,8]
        session=response_session(result={'accepted_ids':[]})
        self.assertTrue(await start_events.sync_once(session, 123))
        self.assertEqual(session.post.call_args.kwargs['json']['pending_events'],8)
        self.conn.execute.assert_not_awaited()

    async def test_backoff_is_capped(self):
        self.row['attempts']=1000
        with self.assertLogs('start_events',level='WARNING'):
            await start_events.sync_once(response_session(status=503), 123)
        self.assertEqual(self.conn.execute.call_args.args[2],3600)

    async def test_not_configured_does_not_send_and_keeps_database_intact(self):
        with patch.object(start_events,'MARKETING_EVENTS_TOKEN',''), self.assertLogs('start_events',level='WARNING'):
            await start_events.delivery_loop(123)
        self.conn.execute.assert_not_awaited()

    async def test_cancellation_propagates(self):
        session=response_session(failure=asyncio.CancelledError())
        with self.assertRaises(asyncio.CancelledError):
            await start_events.sync_once(session, 123)
        self.conn.execute.assert_not_awaited()


class StartCaptureTests(unittest.IsolatedAsyncioTestCase):
    async def capture(self,is_new):
        conn=MagicMock()
        conn.fetchval=AsyncMock(side_effect=[is_new,uuid4()])
        conn.execute=AsyncMock()
        transaction=MagicMock()
        transaction.__aenter__=AsyncMock(); transaction.__aexit__=AsyncMock(return_value=False)
        conn.transaction.return_value=transaction
        event={'bot_id':123,'message_id':7,'occurred_at':datetime.now(timezone.utc),
               'raw_payload':'start_youtube-stas_organic_bio','attribution':{'utm_source':'youtube-stas'}}
        with patch.object(database,'DB_POOL',pool_for(conn)):
            await database.upsert_user(55,55,'user','old-source','youtube-stas','bio',start_event=event)
        return conn,transaction

    async def test_new_user_and_event_commit_in_one_transaction(self):
        conn,transaction=await self.capture(True)
        transaction.__aenter__.assert_awaited_once(); transaction.__aexit__.assert_awaited_once()
        event_args=conn.execute.call_args.args
        self.assertIn('ON CONFLICT(bot_id,chat_id,message_id) DO NOTHING',event_args[0])
        self.assertIs(event_args[-1],True)

    async def test_returning_user_keeps_original_source_but_records_new_start(self):
        conn,_=await self.capture(False)
        update=conn.execute.call_args_list[0].args[0]
        self.assertIn('UPDATE tg_users',update); self.assertNotIn('source=',update)
        self.assertIs(conn.execute.call_args.args[-1],False)

    async def test_same_message_has_stable_event_id_across_retry(self):
        first,_=await self.capture(True)
        repeat,_=await self.capture(False)
        self.assertEqual(first.execute.call_args.args[1],repeat.execute.call_args.args[1])

    async def test_save_failure_exits_transaction_with_exception(self):
        conn=MagicMock(); conn.fetchval=AsyncMock(side_effect=[True,uuid4()])
        conn.execute=AsyncMock(side_effect=RuntimeError('test failure'))
        transaction=MagicMock(); transaction.__aenter__=AsyncMock(); transaction.__aexit__=AsyncMock(return_value=False)
        conn.transaction.return_value=transaction
        with patch.object(database,'DB_POOL',pool_for(conn)), self.assertRaises(RuntimeError):
            await database.upsert_user(1,1,None,start_event={'bot_id':123,'message_id':1,
                'occurred_at':datetime.now(timezone.utc),'raw_payload':''})
        self.assertIs(transaction.__aexit__.call_args.args[0],RuntimeError)


class ClickMetadataTests(unittest.IsolatedAsyncioTestCase):
    async def test_resolves_token_without_exposing_identity(self):
        metadata=dict(utm_source='youtube-stas',utm_medium='organic',utm_campaign='bio',utm_content='',utm_term='',click_token='a'*32)
        with patch('marketing_links._fetch_metadata',return_value=metadata) as fetch:
            self.assertEqual(await resolve_marketing_start('click_'+'a'*32),metadata)
            fetch.assert_called_once_with('click/'+'a'*32)

    async def test_requested_block_survives_metadata_outage(self):
        with patch('marketing_links._fetch_metadata',side_effect=OSError()),self.assertLogs('marketing_links',level='WARNING'):
            result=await resolve_marketing_start('click_'+'a'*32+'_consultation')
        self.assertEqual(result['bot_block'],'consultation')

    async def test_bad_click_tokens_never_trigger_external_lookup(self):
        with patch('marketing_links._fetch_metadata') as fetch:
            for payload in ('click_../../etc/passwd','click_'+'z'*32,'click_'+'a'*100):
                self.assertIsNone(await resolve_marketing_start(payload))
            fetch.assert_not_called()


if __name__=='__main__':
    unittest.main()
