"""Seeded value provider used to build the truth tables.

SEAM: IkiDataGenerator is not published on PyPI, so this module is a self-contained stand-in. Every function
takes an explicit `random.Random` stream, so swapping in IkiDataGenerator later means re-implementing only
this file (company_name, full_name, email_address, phone, sequence, product_name, sentences, money).
"""

from __future__ import annotations

import re
import unicodedata
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import random

SURNAMES = [
    "Santos",
    "Reyes",
    "Cruz",
    "Bautista",
    "Ocampo",
    "Garcia",
    "Mendoza",
    "Torres",
    "Villanueva",
    "Castillo",
    "Ramos",
    "Aquino",
    "Navarro",
    "Dizon",
    "Salazar",
    "Peñafiel",
    "Muñoz",
    "Ibáñez",
    "Domingo",
    "Lacson",
    "Soriano",
    "Valdez",
    "Pascual",
    "Padilla",
    "Gonzales",
    "Hernandez",
    "Tolentino",
    "Magno",
    "Esguerra",
    "Fernandez",
    "Macaraeg",
    "Dumlao",
    "Evangelista",
    "Manalo",
    "Panganiban",
    "Quizon",
    "Rivera",
    "Sison",
    "Tablante",
    "Umali",
    "Vergara",
    "Yap",
    "Zamora",
    "Abad",
    "Basco",
    "Cabrera",
    "Delos Reyes",
    "Enriquez",
    "Flores",
    "Guevarra",
    "Herrera",
    "Ilagan",
    "Jacinto",
    "Katigbak",
    "Luna",
    "Medina",
    "Nepomuceno",
]
FIRST = [
    "Juan",
    "Maria",
    "Jose",
    "Ana",
    "Carlo",
    "Liza",
    "Mark",
    "Grace",
    "Paolo",
    "Angela",
    "Rico",
    "Bea",
    "Noel",
    "Joy",
    "Ramon",
    "Tess",
    "Lito",
    "Cora",
    "Ben",
    "Mia",
    "Dante",
    "Nena",
    "Ariel",
    "Pia",
    "Gerry",
    "Lea",
]
INDUSTRY = {
    "construction_material": [
        "Hardware",
        "Builders",
        "Steel",
        "Cement",
        "Lumber",
        "Industrial",
        "Electrical",
        "Plumbing",
    ],
    "ingredient": ["Foods", "Provisions", "Poultry", "Beverages", "Fresh Produce", "Meats", "Dairy", "Packaging"],
    "office_supply": [
        "Stationery",
        "Paper",
        "Office Products",
        "Printing",
        "Furniture",
        "Marketing",
        "Supply",
        "Trading",
    ],
}
SUFFIX = ["Inc", "Corp", "Co", "Corporation", "Incorporated", "Ltd"]
BRANCHES = ["Makati", "Cebu", "Davao", "Iloilo", "Cagayan de Oro", "Baguio", "Quezon City", "Pasig"]

ITEM_BASES = {
    "construction_material": {
        "Cement & Aggregates": ["Portland Cement", "Washed Sand", "Gravel 3/4", "Hollow Blocks", "Ready Mix"],
        "Steel & Rebar": ["Deformed Bar", "Tie Wire", "GI Sheet", "Angle Bar", "Steel Plate"],
        "Lumber": ["Coco Lumber", "Plywood", "Marine Board", "Phenolic Board", "Wood Post"],
        "Plumbing": ["PVC Pipe", "Elbow Fitting", "Gate Valve", "Water Tank", "Faucet"],
        "Electrical": ["THHN Wire", "Circuit Breaker", "Conduit", "Junction Box", "LED Panel"],
        "Paint & Finishes": ["Latex Paint", "Primer", "Epoxy", "Ceramic Tile", "Tile Grout"],
    },
    "ingredient": {
        "Dry Goods": ["Jasmine Rice", "Flour", "Sugar", "Cooking Oil", "Soy Sauce"],
        "Meat & Poultry": ["Chicken Breast", "Pork Belly", "Beef Brisket", "Ground Pork", "Whole Chicken"],
        "Produce": ["Calamansi", "Onion", "Garlic", "Tomato", "Cabbage"],
        "Seafood": ["Bangus", "Tilapia", "Shrimp", "Squid", "Tuna Belly"],
        "Condiments": ["Cane Vinegar", "Fish Sauce", "Banana Ketchup", "Oyster Sauce", "Peppercorn"],
    },
    "office_supply": {
        "Paper": ["Bond Paper A4", "Bond Paper Long", "Manila Folder", "Construction Paper", "Index Card"],
        "Writing": ["Ballpen Blue", "Whiteboard Marker", "Pencil No.2", "Highlighter", "Permanent Marker"],
        "Equipment": ["Stapler", "Hole Puncher", "Scissors", "Calculator", "Label Printer"],
        "Classroom": ["Chalk", "Eraser", "Flash Cards", "Exam Booklet", "Notebook"],
    },
}
VARIANTS = ["Standard", "Heavy Duty", "Economy", "Premium", "Bulk", "Value", "Pro", "Basic"]
CANON_UNITS = ["pcs", "box", "kg", "liter", "bag", "set", "roll"]
UNIT_BY_CATEGORY_HINT = {
    "Cement & Aggregates": "bag",
    "Steel & Rebar": "pcs",
    "Lumber": "pcs",
    "Plumbing": "pcs",
    "Electrical": "roll",
    "Paint & Finishes": "liter",
    "Dry Goods": "kg",
    "Meat & Poultry": "kg",
    "Produce": "kg",
    "Seafood": "kg",
    "Condiments": "liter",
    "Paper": "box",
    "Writing": "box",
    "Equipment": "set",
    "Classroom": "box",
}

SAFE_NOTES = [
    "Deliver to the main warehouse before noon",
    "Rush order for the weekend",
    "Use the rear gate for unloading",
    "Confirm quantities on delivery",
    "Partial delivery accepted",
    "Coordinate with the site foreman",
    "Include delivery receipt with the shipment",
    "Replacement for the damaged items from last order",
    "Price is per agreement for this quarter",
    "Please pack separately per branch",
]
PII_NOTES = [
    "Call {name} at {phone} to confirm delivery",
    "Send the receipt to {email}",
    "Contact {name} ({email}) on arrival",
    "Gate pass under {name}, mobile {phone}",
]

HOSTILE = [
    "<script>alert(1)</script>",
    "'; DROP TABLE users; --",
    "{{7*7}}",
    "${jndi:ldap://x.example/a}",
    "../../etc/passwd",
    "Ω≈ç√∫˜µ≤≥÷",  # noqa: RUF001 - deliberately hostile text
    "田中さんにあげて下さい",
    "\u202eevil.txt",
    "🏳️‍🌈 rainbow",
    '"quoted", with, commas; and semicolons',
    "line1\nline2",
    "=cmd|' /C calc'!A0",
    "NULL",
    "undefined",
    "<img src=x onerror=alert(1)>",
    "%s%s%s%n",
    "Robert'); DROP TABLE Students;--",
    "A" * 300,
    "   ",
    "\t\ttabbed",
    "ÿþ",
    "<?xml version='1.0'?><!DOCTYPE r [<!ENTITY x SYSTEM 'file:///etc/passwd'>]>",
]
HOSTILE_ASCII = [h for h in HOSTILE if all(ord(c) < 128 for c in h)]

_LEGAL = re.compile(r"\b(inc|incorporated|corp|corporation|co|company|ltd|llc)\b\.?", re.I)


def norm_for_uniqueness(name: str) -> str:
    s = unicodedata.normalize("NFKD", name)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower().replace("&", " and ")
    s = _LEGAL.sub(" ", s)
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", s).split())


def company_name(rng: random.Random, flavor: str) -> str:
    a, b = rng.sample(SURNAMES, 2)
    industry = rng.choice(INDUSTRY[flavor])
    suffix = rng.choice(SUFFIX)
    style = rng.random()
    if style < 0.45:
        return f"{a} & {b} {industry} {suffix}."
    if style < 0.75:
        return f"{a} {industry} {suffix}"
    return f"{a} {b} {industry} {suffix}."


def full_name(rng: random.Random) -> str:
    return f"{rng.choice(FIRST)} {rng.choice(SURNAMES)}"


def email_address(rng: random.Random, name: str, domain_hint: str = "") -> str:
    local = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower().replace(" ", ".")
    domain = domain_hint or rng.choice(["example.ph", "mail.example.com", "corp.example.org"])
    return f"{local}{rng.randint(1, 99)}@{domain}"


def phone(rng: random.Random) -> str:
    return f"09{rng.randint(10, 99)} {rng.randint(100, 999)} {rng.randint(1000, 9999)}"


def tin(rng: random.Random) -> str:
    return f"{rng.randint(100, 999)}-{rng.randint(100, 999)}-{rng.randint(100, 999)}-000"


def sentence(rng: random.Random) -> str:
    return rng.choice(SAFE_NOTES)
