-- One-time setup. Run it once as an identity that can create catalogs and governed tags.
-- The bundle creates everything else.

CREATE CATALOG IF NOT EXISTS tagpoc_dev;
CREATE CATALOG IF NOT EXISTS tagpoc_tst;

CREATE SCHEMA IF NOT EXISTS tagpoc_dev.hr;
CREATE SCHEMA IF NOT EXISTS tagpoc_tst.hr;

-- A governed tag belongs to the account, so both catalogs use the same one.
-- The values are placeholders, ordered from the weakest to the strictest.
CREATE GOVERNED TAG pii_classification
  DESCRIPTION 'Classification of a column for the tag propagation prototype.'
  VALUES ('non_pii', 'non_sensitive_pii', 'sensitive_pii');
