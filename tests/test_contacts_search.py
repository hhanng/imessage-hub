"""Apple Contacts search: accents, whole words, and numbers kept as saved."""

import sqlite3

from imessage_hub.contacts import ContactsResolver


def test_search(tmp_path):
    path = tmp_path / "AddressBook-v22.abcddb"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE ZABCDRECORD (Z_PK INTEGER, ZFIRSTNAME, ZLASTNAME, ZORGANIZATION, ZNICKNAME);
        CREATE TABLE ZABCDPHONENUMBER (ZOWNER INTEGER, ZFULLNUMBER);
        CREATE TABLE ZABCDEMAILADDRESS (ZOWNER INTEGER, ZADDRESSNORMALIZED);
        INSERT INTO ZABCDRECORD VALUES (1, 'Đức', 'Test', NULL, NULL), (2, 'Vietnam', 'Shop', NULL, NULL),
                                       (3, 'Nam', NULL, NULL, NULL), (4, 'Nam', 'Anh', NULL, NULL);
        INSERT INTO ZABCDPHONENUMBER VALUES (1, '+84 912 345 678'), (2, '2145550101'), (3, '2145550102'),
                                            (4, '2145550103');
        INSERT INTO ZABCDEMAILADDRESS VALUES (1, 'duc@example.com');
        """
    )
    conn.commit()
    conn.close()
    book = ContactsResolver()
    book._discover_addressbook_dbs = lambda: [path, path]  # the same person synced twice

    assert book.search("duc") == [{"name": "Đức Test", "handles": ["+84 912 345 678", "duc@example.com"]}]
    assert [c["name"] for c in book.search("nam")] == ["Nam"]
    assert [c["name"] for c in book.search("anh")] == ["Nam Anh"]
    assert book.search("") == []
