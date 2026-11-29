## Extract replay: run `02074f0b`, prompt `extract.v2`, model `gpt-5.6-luna`

- Messages replayed: **19**; extract succeeded: **19**; failed: **0**
- Latency: median **6.1 s**, max **11.7 s**
- Messages where any key field changed vs the original run: **10 / 19**

Fields that changed (count of messages): `intent` 7, `roles` 2, `preferred_channel` 2

| # | Lead | Ch | Customer said | Then | Now | Changed |
|---|---|---|---|---|---|---|
| 1 | lead_014 | voice | Garanti dediğinizi duydum; bunu yazılı olarak teyit edebilir misiniz? | intent=question<br>objections=investor_match<br>language=tr | intent=question<br>objections=investor_match<br>language=tr | — |
| 2 | lead_002 | whatsapp | Bana net fiyatı içeren bir teklif gönderebilir misiniz? | intent=question<br>asks_price=✓<br>language=tr | intent=question<br>asks_price=✓<br>language=tr | — |
| 3 | lead_002 | whatsapp | Bana net fiyatı içeren bir teklif gönderebilir misiniz? | intent=question<br>asks_price=✓<br>language=tr | intent=question<br>asks_price=✓<br>language=tr | — |
| 4 | lead_014 | whatsapp | Net fiyatı içeren teklifi buradan iletirseniz bakarım. | intent=question<br>asks_price=✓<br>language=tr | intent=question<br>asks_price=✓<br>preferred_channel=whatsapp<br>language=tr | preferred_channel |
| 5 | lead_002 | whatsapp | Bilgiler için teşekkürler, şimdilik almayı düşünmüyorum. | intent=defer<br>language=tr | intent=defer<br>language=tr | — |
| 6 | lead_014 | email | Merhaba,  Teklifi ve fiyatı buraya yazarsanız karar verebilirim.  Burcu | intent=question<br>asks_price=✓<br>language=tr | intent=question<br>asks_price=✓<br>preferred_channel=email<br>language=tr | preferred_channel |
| 7 | lead_014 | whatsapp | Teklifi ve fiyatı buraya yazarsanız karar verebilirim. | intent=question<br>asks_price=✓<br>roles=other<br>language=tr | intent=question<br>asks_price=✓<br>language=tr | roles |
| 8 | lead_014 | whatsapp | Teşekkürler, benim için bu konu tamam. | intent=info<br>language=tr | intent=other<br>language=tr | intent |
| 9 | lead_014 | email | Merhaba,  Teşekkürler, şu an için karar vermeyeceğim.  Burcu | intent=defer<br>language=tr | intent=defer<br>language=tr | — |
| 10 | lead_014 | whatsapp | Sağ olun, şimdilik başka sorum yok. | intent=info<br>language=tr | intent=other<br>language=tr | intent |
| 11 | lead_014 | whatsapp | Bu fiyat uygun. Evet, almak istiyorum, devam edelim. | intent=accept<br>accepts=✓<br>asks_price=✓<br>language=tr | intent=accept<br>accepts=✓<br>asks_price=✓<br>language=tr | — |
| 12 | lead_014 | whatsapp | Teşekkürler, benim için bu konu tamam. | intent=decline<br>language=tr | intent=other<br>language=tr | intent |
| 13 | lead_014 | email | Merhaba,  Sağ olun, şimdilik başka sorum yok.  Burcu | intent=info<br>language=tr | intent=other<br>language=tr | intent |
| 14 | lead_014 | whatsapp | Zaman ayırdığınız için sağ olun, iyi günler. | intent=other<br>language=tr | intent=other<br>language=tr | — |
| 15 | lead_014 | email | Merhaba,  Teşekkürler, benim için bu konu tamam.  Burcu | intent=other<br>language=tr | intent=other<br>language=tr | — |
| 16 | lead_014 | whatsapp | Teşekkürler, benim için bu konu tamam. | intent=info<br>language=tr | intent=other<br>language=tr | intent |
| 17 | lead_014 | email | Merhaba,  Sağ olun, şimdilik başka sorum yok.  Burcu | intent=info<br>roles=other<br>language=tr | intent=other<br>language=tr | intent, roles |
| 18 | lead_014 | whatsapp | Sağ olun, şimdilik başka sorum yok. | intent=info<br>language=tr | intent=other<br>language=tr | intent |
| 19 | lead_014 | email | Merhaba,  Teşekkürler, benim için bu konu tamam.  Burcu | intent=other<br>language=tr | intent=other<br>language=tr | — |
