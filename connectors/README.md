# Arien-One Connectors

These optional connectors run as separate Python processes. Each follows the [version 1 connector contract](../CONNECTOR-CONTRACT.md). Configure it as a connector source in Arien-One and provide the credentials and permissions required by its source system.

| Connector | What it reads | Verification |
| --- | --- | --- |
| [MySQL and MariaDB](mysql/README.md) | Tables, row permissions, and committed changes from the binary log | Tested with MySQL 8.4.13 and MariaDB 10.11 |
| [SharePoint](sharepoint/README.md) | Microsoft 365 document libraries and permissions through Graph and SharePoint REST | Tested against a stand-in for Graph. A real Microsoft 365 tenant trial is outstanding. |
| [SAP](sap/README.md) | Configured SAP S/4HANA or ECC views and authorizations through OData | Tested against a stand-in for SAP Gateway. A real SAP system trial is outstanding. |

Use Python 3. Install the dependencies listed in the MySQL or SharePoint connector directory when using either connector. SAP uses the Python standard library. Run the connector inside the same environment as the Arien-One executable, with access to its configured source.

## Check your configuration

With `a-one` on your PATH and a connector configuration ready, use the conformance command for your source from the distribution repository root.

```sh
a-one connector-test -- python3 connectors/mysql/mysql_connector.py /path/to/mysql.json
a-one connector-test -- python3 connectors/sharepoint/sharepoint_connector.py /path/to/sharepoint.json
a-one connector-test -- python3 connectors/sap/sap_connector.py /path/to/sap.json
```

The kit starts the connector, reads the configured source through its normal permissions, and reports each check. Use the connector-specific setup instructions above.

The connector code in this directory is licensed under the [MIT License](LICENSE).
