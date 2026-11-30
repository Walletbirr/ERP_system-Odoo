def migrate(cr, version):
    """Existing LCs and settlements had one generic fee and VAT. Keep their
    amounts by carrying them over to the new explicit charge fields, so
    nothing already entered or posted changes."""
    cr.execute("""
        UPDATE lc_management
           SET opening_service_charge = opening_fee,
               opening_service_vat = COALESCE(opening_vat_amount, 0)
         WHERE COALESCE(opening_fee, 0) > 0
           AND COALESCE(opening_service_charge, 0) = 0
           AND COALESCE(opening_swift_charge, 0) = 0
    """)
    cr.execute("""
        UPDATE lc_settlement_line
           SET settlement_service_charge = settlement_fee,
               settlement_swift_vat = COALESCE(settlement_vat_amount, 0)
         WHERE COALESCE(settlement_fee, 0) > 0
           AND COALESCE(settlement_service_charge, 0) = 0
           AND COALESCE(settlement_swift_charge, 0) = 0
    """)
