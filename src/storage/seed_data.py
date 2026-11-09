"""
Seed initial master data into NMS Flora database using ground-truth entries from Hosur market samples.
"""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from storage.database import DatabaseManager


def seed_master_data():
    db = DatabaseManager("nms_flora.db")

    # Sample Customers (Farmers / Growers)
    customers = [
        ("Lohith", "Hosur", "+91 99442 71913"),
        ("Rambabu", "Assam", "+91 98450 11223"),
        ("Arun", "M. Halli", "+91 94430 33445"),
        ("Sathish", "V.C.H", "+91 97890 55667"),
        ("Rudresh", "Kolar", "+91 91234 56780"),
        ("Roopesh", "Bagad", "+91 99887 76655"),
    ]
    for name, loc, ph in customers:
        db.create_customer(name, loc, ph)

    # Sample Dealers (Buyers)
    dealers = [
        ("Vinod Marya", "Hosur Market", "+91 98942 33617"),
        ("Lalit Hosur", "Hosur Town", "+91 70101 02623"),
        ("Madhu Lalit", "Hosur Market", "+91 99442 71913"),
        ("Nagaraj Telugu", "Bangalore Road", "+91 94422 11002"),
        ("Anand Vadi", "Hosur", "+91 97881 22334"),
    ]
    for name, loc, ph in dealers:
        db.create_dealer(name, loc, ph)

    # Flower Varieties
    flowers = [
        ("Small Rose (Red)", "kg", 120.0),
        ("Small Rose (Yellow)", "kg", 130.0),
        ("Jasmine (Gundu)", "kg", 300.0),
        ("Button Rose", "kg", 160.0),
        ("Marigold (Orange)", "kg", 50.0),
    ]
    for name, unit, rate in flowers:
        db.create_flower(name, unit, rate)

    print("Master data seeded successfully into nms_flora.db.")


if __name__ == '__main__':
    seed_master_data()
