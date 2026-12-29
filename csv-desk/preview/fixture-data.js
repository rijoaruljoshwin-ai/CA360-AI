window.__CA360_PREVIEW_FIXTURE__ = {
  "clients": [
    {
      "id": "c1",
      "name": "Synthetic Quick sample",
      "status": "Active",
      "gstin": "DEMO-ONLY",
      "staff": "Synthetic reviewer"
    },
    {
      "id": "c2",
      "name": "Synthetic Boundary sample",
      "status": "Active",
      "gstin": "DEMO-ONLY",
      "staff": "Synthetic reviewer"
    },
    {
      "id": "c3",
      "name": "Synthetic Repeat sample",
      "status": "Active",
      "gstin": "DEMO-ONLY",
      "staff": "Synthetic reviewer"
    }
  ],
  "cases": {
    "c1": {
      "books": "Invoice ID,Supplier,Supplier GSTIN,Taxable Value\nINV-001,Supplier A,DEMO-29AAAAA1111,10000\nINV-002,Supplier B,DEMO-29BBBBB2222,8000\nINV-003,Supplier C,DEMO-29CCCCC3333,5000\n",
      "gstr2b": "Invoice ID,Supplier,Supplier GSTIN,Taxable Value\nINV-001,Supplier A,DEMO-29AAAAA1111,10000\nINV-002,Supplier B,DEMO-29BBBBB2222,7500\n",
      "reconciliation": {
        "id": "rec-dc388973",
        "run_id": "rec-dc388973",
        "client_id": "c1",
        "period": "2026-11",
        "total_records": 3,
        "matched_count": 1,
        "exception_count": 2,
        "books_total": 23000.0,
        "gstr2b_total": 17500.0,
        "variance": 5500.0,
        "rows": [
          {
            "invoice_no": "INV-001",
            "supplier_id": "DEMO-29AAAAA1111",
            "finding_id": null,
            "books_rows": [
              2
            ],
            "gstr2b_rows": [
              2
            ],
            "supplier": "Supplier A",
            "books": 10000.0,
            "gstr_2b": 10000.0,
            "difference": 0.0,
            "exact_amounts": {
              "books_value": "10000.00",
              "gstr2b_value": "10000.00",
              "difference": "0.00"
            },
            "status": "Matched",
            "severity": "success",
            "books_file": "synthetic_purchase_register.csv",
            "gstr2b_file": "synthetic_gstr2b.csv"
          },
          {
            "invoice_no": "INV-002",
            "supplier_id": "DEMO-29BBBBB2222",
            "finding_id": "F-0E4C4D",
            "books_rows": [
              3
            ],
            "gstr2b_rows": [
              3
            ],
            "supplier": "Supplier B",
            "books": 8000.0,
            "gstr_2b": 7500.0,
            "difference": 500.0,
            "exact_amounts": {
              "books_value": "8000.00",
              "gstr2b_value": "7500.00",
              "difference": "500.00"
            },
            "status": "₹500 difference",
            "severity": "warning",
            "books_file": "synthetic_purchase_register.csv",
            "gstr2b_file": "synthetic_gstr2b.csv"
          },
          {
            "invoice_no": "INV-003",
            "supplier_id": "DEMO-29CCCCC3333",
            "finding_id": "F-E47385",
            "books_rows": [
              4
            ],
            "gstr2b_rows": [],
            "supplier": "Supplier C",
            "books": 5000.0,
            "gstr_2b": null,
            "difference": 5000.0,
            "exact_amounts": {
              "books_value": "5000.00",
              "gstr2b_value": null,
              "difference": null
            },
            "status": "Missing in 2B",
            "severity": "error",
            "books_file": "synthetic_purchase_register.csv",
            "gstr2b_file": "synthetic_gstr2b.csv"
          }
        ],
        "summary": {
          "purchase_total": "23000.00",
          "gstr2b_total": "17500.00",
          "canonical_purchase_total": "23000.00",
          "canonical_gstr2b_total": "17500.00",
          "matched": 1,
          "mismatched": 1,
          "missing_in_2b": 1,
          "missing_in_books": 0,
          "duplicate_rows": 0,
          "unique_exceptions": 2,
          "total_exceptions": 2,
          "difference": "5500.00",
          "canonical_difference": "5500.00"
        },
        "findings": [
          {
            "finding_id": "F-0E4C4D",
            "invoice_id": "INV-002",
            "supplier_id": "DEMO-29BBBBB2222",
            "status": "VALUE_MISMATCH",
            "severity": "MEDIUM",
            "books_value": "8000.00",
            "gstr2b_value": "7500.00",
            "difference": "500.00",
            "source_row_number": 3,
            "explanation": "Taxable value mismatch on INV-002: Books INR 8000.00 vs GSTR-2B INR 7500.00 (difference INR 500.00).",
            "recommended_action": "Verify original tax invoice and credit/debit notes for CA review."
          },
          {
            "finding_id": "F-E47385",
            "invoice_id": "INV-003",
            "supplier_id": "DEMO-29CCCCC3333",
            "status": "MISSING_IN_2B",
            "severity": "HIGH",
            "books_value": "5000.00",
            "gstr2b_value": null,
            "difference": null,
            "source_row_number": 4,
            "explanation": "Invoice INV-003 (INR 5000.00) is in Purchase Register but absent in GSTR-2B.",
            "recommended_action": "Request supplier GSTR-1 filing confirmation; do not treat as confirmed tax loss."
          }
        ],
        "draft_action": "Request missing invoice evidence (inv-003) and review the ₹500 difference on inv-002 before CA approval."
      }
    },
    "c2": {
      "books": "supplier_id,invoice_id,invoice_date,taxable_value\nS,ZERO,2026-11-01,0.00\nS,ABSENT,2026-11-01,0.00\nS,BAD,2026-11-01,abc\nS,BLANK,2026-11-01,\nS,BIG,2026-11-01,92233720368547758.07\nS,MATCHMAX,2026-11-01,92233720368547758.07\n",
      "gstr2b": "supplier_id,invoice_id,invoice_date,taxable_value\nS,ZERO,2026-11-01,0.00\nS,BIG,2026-11-01,92233720368547758.06\nS,MATCHMAX,2026-11-01,92233720368547758.07\n",
      "reconciliation": {
        "id": "rec-b79a6c12",
        "run_id": "rec-b79a6c12",
        "client_id": "c2",
        "period": "2026-11",
        "total_records": 6,
        "matched_count": 2,
        "exception_count": 4,
        "books_total": 1.8446744073709552e+17,
        "gstr2b_total": 1.8446744073709552e+17,
        "variance": 0.01,
        "rows": [
          {
            "invoice_no": "BAD",
            "supplier": "S",
            "books": null,
            "gstr_2b": null,
            "difference": 0.0,
            "exact_amounts": {
              "books_value": null,
              "gstr2b_value": null,
              "difference": null
            },
            "status": "Invalid Record",
            "severity": "error",
            "finding_id": "F-CA788C",
            "books_rows": [
              4
            ],
            "supplier_id": "S",
            "books_file": "synthetic_purchase_register.csv",
            "gstr2b_file": "synthetic_gstr2b.csv"
          },
          {
            "invoice_no": "BLANK",
            "supplier": "S",
            "books": null,
            "gstr_2b": null,
            "difference": 0.0,
            "exact_amounts": {
              "books_value": null,
              "gstr2b_value": null,
              "difference": null
            },
            "status": "Invalid Record",
            "severity": "error",
            "finding_id": "F-7744A4",
            "books_rows": [
              5
            ],
            "supplier_id": "S",
            "books_file": "synthetic_purchase_register.csv",
            "gstr2b_file": "synthetic_gstr2b.csv"
          },
          {
            "invoice_no": "ABSENT",
            "supplier_id": "S",
            "finding_id": "F-C20E97",
            "books_rows": [
              3
            ],
            "gstr2b_rows": [],
            "supplier": "S",
            "books": 0.0,
            "gstr_2b": null,
            "difference": 0.0,
            "exact_amounts": {
              "books_value": "0.00",
              "gstr2b_value": null,
              "difference": null
            },
            "status": "Missing in 2B",
            "severity": "error",
            "books_file": "synthetic_purchase_register.csv",
            "gstr2b_file": "synthetic_gstr2b.csv"
          },
          {
            "invoice_no": "BIG",
            "supplier_id": "S",
            "finding_id": "F-F49F22",
            "books_rows": [
              6
            ],
            "gstr2b_rows": [
              3
            ],
            "supplier": "S",
            "books": 9.223372036854776e+16,
            "gstr_2b": 9.223372036854776e+16,
            "difference": 0.01,
            "exact_amounts": {
              "books_value": "92233720368547758.07",
              "gstr2b_value": "92233720368547758.06",
              "difference": "0.01"
            },
            "status": "₹0.01 difference",
            "severity": "warning",
            "books_file": "synthetic_purchase_register.csv",
            "gstr2b_file": "synthetic_gstr2b.csv"
          },
          {
            "invoice_no": "MATCHMAX",
            "supplier_id": "S",
            "finding_id": null,
            "books_rows": [
              7
            ],
            "gstr2b_rows": [
              4
            ],
            "supplier": "S",
            "books": 9.223372036854776e+16,
            "gstr_2b": 9.223372036854776e+16,
            "difference": 0.0,
            "exact_amounts": {
              "books_value": "92233720368547758.07",
              "gstr2b_value": "92233720368547758.07",
              "difference": "0.00"
            },
            "status": "Matched",
            "severity": "success",
            "books_file": "synthetic_purchase_register.csv",
            "gstr2b_file": "synthetic_gstr2b.csv"
          },
          {
            "invoice_no": "ZERO",
            "supplier_id": "S",
            "finding_id": null,
            "books_rows": [
              2
            ],
            "gstr2b_rows": [
              2
            ],
            "supplier": "S",
            "books": 0.0,
            "gstr_2b": 0.0,
            "difference": 0.0,
            "exact_amounts": {
              "books_value": "0.00",
              "gstr2b_value": "0.00",
              "difference": "0.00"
            },
            "status": "Matched",
            "severity": "success",
            "books_file": "synthetic_purchase_register.csv",
            "gstr2b_file": "synthetic_gstr2b.csv"
          }
        ],
        "summary": {
          "purchase_total": "184467440737095516.14",
          "gstr2b_total": "184467440737095516.13",
          "canonical_purchase_total": "184467440737095516.14",
          "canonical_gstr2b_total": "184467440737095516.13",
          "matched": 2,
          "mismatched": 1,
          "missing_in_2b": 1,
          "missing_in_books": 0,
          "duplicate_rows": 0,
          "unique_exceptions": 4,
          "total_exceptions": 4,
          "difference": "0.01",
          "canonical_difference": "0.01"
        },
        "findings": [
          {
            "finding_id": "F-CA788C",
            "invoice_id": "BAD",
            "supplier_id": "S",
            "status": "INVALID_RECORD",
            "severity": "HIGH",
            "books_value": null,
            "gstr2b_value": null,
            "difference": null,
            "source_row_number": 4,
            "explanation": "invalid taxable_value 'abc'",
            "recommended_action": "Correct invalid invoice field in source register before re-running."
          },
          {
            "finding_id": "F-7744A4",
            "invoice_id": "BLANK",
            "supplier_id": "S",
            "status": "INVALID_RECORD",
            "severity": "HIGH",
            "books_value": null,
            "gstr2b_value": null,
            "difference": null,
            "source_row_number": 5,
            "explanation": "missing taxable_value",
            "recommended_action": "Correct invalid invoice field in source register before re-running."
          },
          {
            "finding_id": "F-C20E97",
            "invoice_id": "ABSENT",
            "supplier_id": "S",
            "status": "MISSING_IN_2B",
            "severity": "HIGH",
            "books_value": "0.00",
            "gstr2b_value": null,
            "difference": null,
            "source_row_number": 3,
            "explanation": "Invoice ABSENT (INR 0.00) is in Purchase Register but absent in GSTR-2B.",
            "recommended_action": "Request supplier GSTR-1 filing confirmation; do not treat as confirmed tax loss."
          },
          {
            "finding_id": "F-F49F22",
            "invoice_id": "BIG",
            "supplier_id": "S",
            "status": "VALUE_MISMATCH",
            "severity": "MEDIUM",
            "books_value": "92233720368547758.07",
            "gstr2b_value": "92233720368547758.06",
            "difference": "0.01",
            "source_row_number": 6,
            "explanation": "Taxable value mismatch on BIG: Books INR 92233720368547758.07 vs GSTR-2B INR 92233720368547758.06 (difference INR 0.01).",
            "recommended_action": "Verify original tax invoice and credit/debit notes for CA review."
          }
        ],
        "draft_action": "Request missing invoice evidence (absent) and review invalid record on bad and invalid record on blank and the ₹0.01 difference on big before CA approval."
      }
    },
    "c3": {
      "books": "Invoice ID,Supplier,Supplier GSTIN,Taxable Value\nINV-421,Supplier A,DEMO-29AAAAA1111,10000\nINV-422,Supplier B,DEMO-29BBBBB2222,9200\nINV-423,Supplier C,DEMO-29CCCCC3333,6600\n",
      "gstr2b": "Invoice ID,Supplier,Supplier GSTIN,Taxable Value\nINV-421,Supplier A,DEMO-29AAAAA1111,10000\nINV-422,Supplier B,DEMO-29BBBBB2222,8400\n",
      "reconciliation": {
        "id": "rec-repeat-2",
        "run_id": "rec-repeat-2",
        "client_id": "c3",
        "period": "2026-11",
        "total_records": 3,
        "matched_count": 1,
        "exception_count": 2,
        "books_total": 25800.0,
        "gstr2b_total": 18400.0,
        "variance": 7400.0,
        "rows": [
          {
            "invoice_no": "INV-421",
            "supplier_id": "DEMO-29AAAAA1111",
            "finding_id": null,
            "books_rows": [
              2
            ],
            "gstr2b_rows": [
              2
            ],
            "supplier": "Supplier A",
            "books": 10000.0,
            "gstr_2b": 10000.0,
            "difference": 0.0,
            "exact_amounts": {
              "books_value": "10000.00",
              "gstr2b_value": "10000.00",
              "difference": "0.00"
            },
            "status": "Matched",
            "severity": "success",
            "books_file": "synthetic_purchase_register.csv",
            "gstr2b_file": "synthetic_gstr2b.csv"
          },
          {
            "invoice_no": "INV-422",
            "supplier_id": "DEMO-29BBBBB2222",
            "finding_id": "F-R0902",
            "books_rows": [
              3
            ],
            "gstr2b_rows": [
              3
            ],
            "supplier": "Supplier B",
            "books": 9200.0,
            "gstr_2b": 8400.0,
            "difference": 800.0,
            "exact_amounts": {
              "books_value": "9200.00",
              "gstr2b_value": "8400.00",
              "difference": "800.00"
            },
            "status": "₹800 difference",
            "severity": "warning",
            "books_file": "synthetic_purchase_register.csv",
            "gstr2b_file": "synthetic_gstr2b.csv"
          },
          {
            "invoice_no": "INV-423",
            "supplier_id": "DEMO-29CCCCC3333",
            "finding_id": "F-R0903",
            "books_rows": [
              4
            ],
            "gstr2b_rows": [],
            "supplier": "Supplier C",
            "books": 6600.0,
            "gstr_2b": null,
            "difference": 6600.0,
            "exact_amounts": {
              "books_value": "6600.00",
              "gstr2b_value": null,
              "difference": null
            },
            "status": "Missing in 2B",
            "severity": "error",
            "books_file": "synthetic_purchase_register.csv",
            "gstr2b_file": "synthetic_gstr2b.csv"
          }
        ],
        "summary": {
          "purchase_total": "25800.00",
          "gstr2b_total": "18400.00",
          "canonical_purchase_total": "25800.00",
          "canonical_gstr2b_total": "18400.00",
          "matched": 1,
          "mismatched": 1,
          "missing_in_2b": 1,
          "missing_in_books": 0,
          "duplicate_rows": 0,
          "unique_exceptions": 2,
          "total_exceptions": 2,
          "difference": "7400.00",
          "canonical_difference": "7400.00"
        },
        "findings": [
          {
            "finding_id": "F-R0902",
            "invoice_id": "INV-422",
            "supplier_id": "DEMO-29BBBBB2222",
            "status": "VALUE_MISMATCH",
            "severity": "MEDIUM",
            "books_value": "9200.00",
            "gstr2b_value": "8400.00",
            "difference": "800.00",
            "source_row_number": 3,
            "explanation": "Taxable value mismatch on INV-422: Books INR 9200.00 vs GSTR-2B INR 8400.00 (difference INR 800.00).",
            "recommended_action": "Verify original tax invoice and credit/debit notes for CA review."
          },
          {
            "finding_id": "F-R0903",
            "invoice_id": "INV-423",
            "supplier_id": "DEMO-29CCCCC3333",
            "status": "MISSING_IN_2B",
            "severity": "HIGH",
            "books_value": "6600.00",
            "gstr2b_value": null,
            "difference": null,
            "source_row_number": 4,
            "explanation": "Invoice INV-423 (INR 6600.00) is in Purchase Register but absent in GSTR-2B.",
            "recommended_action": "Request supplier GSTR-1 filing confirmation; do not treat as confirmed tax loss."
          }
        ],
        "draft_action": "Request missing invoice evidence (inv-423) and review the ₹800 difference on inv-422 before CA approval."
      }
    }
  }
};
