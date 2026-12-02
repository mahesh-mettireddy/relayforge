-- Demonstration helper for PRD step 9: revise the amount of one ledger entry and bump its revision
-- (for example revision 7 to 8) so a pending approval based on the old value is invalidated.
-- Run as the example admin role:
--   psql -v trade_ref=SYN-T-000001 -v amount=1234.56 -f revise_amount.sql
UPDATE ledger_entries
   SET amount = :'amount'::numeric(18,2), revision = revision + 1
 WHERE trade_ref = :'trade_ref'
RETURNING trade_ref, amount, currency, revision;
