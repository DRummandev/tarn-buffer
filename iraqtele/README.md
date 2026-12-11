# IRAQTELE (tarn-buffer)

Public content for **IRAQTELE** (`com.rummandev.iraqtele`). Separate from the dollar feed in this repo.

| Path | Purpose |
| --- | --- |
| [`hub/`](hub/) | مكتبتي DivKit layout + [`publish.sh`](hub/publish.sh) |
| [`proxy/`](proxy/) | MTProto collector → orphan branch `iraqtele-proxies` |

## Hub

Edit `hub/layout.json`, then run `./iraqtele/hub/publish.sh`. Set Firebase RC `iraqtele_hub_version` + `iraqtele_hub_layout_url` to the printed commit-pinned URL. Docs: [`hub/README.md`](hub/README.md).

## Proxies

Collector CI publishes:

`https://raw.githubusercontent.com/DRummandev/tarn-buffer/iraqtele-proxies/proxies.json`

Point RC `iraqtele_proxy_list_url` there. Docs: [`proxy/README.md`](proxy/README.md).
