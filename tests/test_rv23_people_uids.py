"""users_db and smb_accounts name the same first number Kiboto gives people (A10)."""


def test_the_people_numbers_are_the_same_in_both_places():
    from backend import users_db
    from backend.services import smb_accounts

    assert users_db.FIRST_PERSON_UID == smb_accounts.FIRST_UID
