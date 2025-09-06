'''
Module: dedupAccounts.py
# Dry-run (test mode)
python3 dedupAccounts.py --dry-run --log-file test.log

# Live execution
python3 dedupAccounts.py --log-file dedup.log


This script automates deduplication of Accounts and Contacts in Vtiger CRM by:
1. Loading existing records into memory.
2. Identifying duplicate groups via exact, normalized, and fuzzy matching (for Accounts by name; for Contacts by email).
3. Validating which field values are usable.
4. Merging non-overlapping and more recent data into a primary record.
5. Reassigning related Contacts from duplicate Accounts to the primary Account.
6. Deleting duplicate Accounts and Contacts.

Usage:
    # Dry-run (logs actions without making changes)
    python dedupAccounts.py --dry-run --log-file dedupe.log

    # Live-run (apply changes)
    python dedupAccounts.py --log-file dedupe.log

Configuration:
    - THRESHOLD: Similarity cutoff for fuzzy matching (default=0.9)
    - INVALID_INT, INVALID_STRINGS: values considered invalid
    - Fields defining uniqueness and merge rules are documented in each function.
'''
import argparse
import difflib
import json
import logging
from datetime import datetime

from importGeneric import (
    loadAccountsToMemory,
    getSessionName,
    getAccountDetails,
    getContactDetails,
    updateAccount,
    sendPostRequest,
    sendRequest,
    full_accounts_dict,
    full_contacts_dict
)

# -- Configuration Constants --
THRESHOLD = 0.9  # Similarity ratio between 0 (no match) and 1 (exact match)
INVALID_INT = {0}
INVALID_STRINGS = {"", "-", None}


def is_valid(field: str, value) -> bool:
    """
    Determine if a given field value is valid for merging.

    Invalid values:
      - Integers: 0
      - Strings: empty, "-", None
      - Email: must contain '@' and '.'

    Args:
        field: Name of the field being evaluated.
        value: The actual value from record.

    Returns:
        True if valid; False otherwise.
    """
    if value is None:
        return False
    if field == 'email':
        return isinstance(value, str) and ('@' in value and '.' in value)
    if isinstance(value, int):
        return value not in INVALID_INT
    if isinstance(value, str):
        return value.strip() not in INVALID_STRINGS
    return True


def normalize(text: str) -> str:
    """
    Normalize a string for comparison: lowercase and remove non-alphanumeric.
    """
    return ''.join(c.lower() for c in text or '' if c.isalnum())


def find_similar(names: list, threshold: float) -> list:
    """
    Group record names into lists of potential duplicates using fuzzy matching.

    Args:
        names: List of record names (e.g., accountname).
        threshold: Similarity threshold.

    Returns:
        A list of groups, each group is a list of similar names.
    """
    groups = []
    visited = set()
    for name in names:
        if name in visited:
            continue
        base = normalize(name)
        matches = []
        for other in names:
            if other == name or other in visited:
                continue
            score = difflib.SequenceMatcher(None, base, normalize(other)).ratio()
            if score >= threshold:
                matches.append(other)
        if matches:
            group = [name] + matches
            visited.update(group)
            groups.append(group)
    return groups


def find_similar_contacts(emails: list, threshold: float) -> list:
    """
    Group contact emails into lists of potential duplicates using fuzzy matching.

    Args:
        emails: List of contact emails.
        threshold: Similarity threshold.

    Returns:
        A list of groups of similar emails.
    """
    groups = []
    visited = set()
    for email in emails:
        if email in visited:
            continue
        matches = []
        for other in emails:
            if other == email or other in visited:
                continue
            score = difflib.SequenceMatcher(None, email.lower(), other.lower()).ratio()
            if score >= threshold:
                matches.append(other)
        if matches:
            group = [email] + matches
            visited.update(group)
            groups.append(group)
    return groups


def merge_fields(primary: dict, duplicate: dict) -> dict:
    """
    Merge fields from duplicate into primary account record according to validity and recency.

    Rules:
      1. If primary value invalid and duplicate valid => copy.
      2. If both valid & differing => choose record with newer modifiedtime.
    """
    for key, dup_val in duplicate.items():
        pri_val = primary.get(key)
        if not is_valid(key, pri_val) and is_valid(key, dup_val):
            primary[key] = dup_val
            logging.info(f"Copied {key}='{dup_val}' into primary record")
        elif is_valid(key, pri_val) and is_valid(key, dup_val) and pri_val != dup_val:
            try:
                p_time = primary.get('modifiedtime', '')
                d_time = duplicate.get('modifiedtime', '')
                if d_time and (not p_time or d_time > p_time):
                    primary[key] = dup_val
                    logging.info(f"Conflict on {key}: updated primary from '{pri_val}' to newer '{dup_val}'")
            except Exception:
                pass
    return primary


def merge_contact_fields(primary: dict, duplicate: dict) -> dict:
    """
    Merge fields from duplicate into primary contact record according to validity and recency.

    Same rules as merge_fields().
    """
    for key, dup_val in duplicate.items():
        pri_val = primary.get(key)
        if not is_valid(key, pri_val) and is_valid(key, dup_val):
            primary[key] = dup_val
            logging.info(f"Copied {key}='{dup_val}' into primary contact")
        elif is_valid(key, pri_val) and is_valid(key, dup_val) and pri_val != dup_val:
            try:
                p_time = primary.get('modifiedtime', '')
                d_time = duplicate.get('modifiedtime', '')
                if d_time and (not p_time or d_time > p_time):
                    primary[key] = dup_val
                    logging.info(f"Conflict on {key}: updated primary contact from '{pri_val}' to newer '{dup_val}'")
            except Exception:
                pass
    return primary


def process_group(group: list, dry_run: bool):
    """
    Merge a group of duplicate Accounts into the first (primary) account.
    """
    primary_name = group[0]
    primary_raw = full_accounts_dict[primary_name]
    primary_id = f"11x{primary_raw}"

    _, resp = getAccountDetails(primary_id)
    primary_data = resp['result'][0]

    for dup_name in group[1:]:
        dup_raw = full_accounts_dict[dup_name]
        dup_id = f"11x{dup_raw}"

        _, dresp = getAccountDetails(dup_id)
        dup_data = dresp['result'][0]

        merged = merge_fields(primary_data, dup_data)
        if merged != primary_data:
            if dry_run:
                logging.info(f"Dry-run: would update primary Account {primary_id}")
            else:
                updateAccount(merged)
                logging.info(f"Updated primary Account {primary_id}")
                sendPostRequest = ('update', 'Accounts', json.dumps({"id": dup_id}))

       


def process_contact_group(group: list, dry_run: bool):
    """
    Merge a group of duplicate Contacts into the first (primary) contact.
    """
    primary_email = group[0]
    primary_id = f"12x{full_contacts_dict[primary_email]}"
    _, presp = getContactDetails(primary_id)
    primary_data = presp['result'][0]

    for dup_email in group[1:]:
        dup_id = f"12x{full_contacts_dict[dup_email]}"
        _, dresp = getContactDetails(dup_id)
        dup_data = dresp['result'][0]

        merged = merge_contact_fields(primary_data, dup_data)
        if merged != primary_data:
            if dry_run:
                logging.info(f"Dry-run: would update Contact {primary_id}")
            else:
                sendPostRequest('update', 'Contacts', json.dumps(merged))
                logging.info(f"Updated Contact {primary_id}")

        # Delete duplicate contact
        if dry_run:
            logging.info(f"Dry-run: would delete Contact {dup_id}")
        else:
            sendPostRequest('delete', 'Contacts', json.dumps({"id": dup_id}))
            logging.info(f"Deleted Contact {dup_id}")


def main():
    parser = argparse.ArgumentParser(description="Deduplicate Vtiger Accounts/Contacts")
    parser.add_argument(
        '--dry-run', action='store_true', help='Log actions without applying changes'
    )
    parser.add_argument(
        '--log-file', type=str, default='dedupe.log', help='Location of log file'
    )
    args = parser.parse_args()

    logging.basicConfig(
        filename=args.log_file,
        level=logging.INFO,
        format='%(asctime)s %(levelname)s: %(message)s'
    )
    logging.info('Deduplication Run Started')

    if not loadAccountsToMemory():
        logging.error('Failed to load Accounts/Contacts into memory. Aborting.')
        return

    # 1. Deduplicate Accounts
    account_names = list(full_accounts_dict.keys())
    account_groups = find_similar(account_names, THRESHOLD)
    logging.info(f"Identified {len(account_groups)} duplicate Account groups")
    for grp in account_groups:
        logging.info(f"Processing Account group: {grp}")
        process_group(grp, args.dry_run)

    # 2. Deduplicate Contacts
    contact_emails = list(full_contacts_dict.keys())
    contact_groups = find_similar_contacts(contact_emails, THRESHOLD)
    logging.info(f"Identified {len(contact_groups)} duplicate Contact groups")
    for grp in contact_groups:
        logging.info(f"Processing Contact group: {grp}")
        process_contact_group(grp, args.dry_run)

    logging.info('Deduplication Run Completed')

if __name__ == '__main__':
    main()
