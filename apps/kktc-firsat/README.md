# KKTC Fırsat

Kullanıcıların mağazada gördüğü indirimleri haritada paylaştığı küçük web uygulaması.
Python 3.9+ dışında kurulum istemez.

```bash
python3 server.py --demo                # örnek kayıtlarla dene (demo.db)
python3 server.py                       # gerçek, boş veritabanı (firsat.db)
python3 server.py --import ornek.csv    # mağaza veya broşür listesini toplu ekle
python3 -m unittest                     # testler
```

Adres: http://127.0.0.1:8000

## Yayına almadan önce

- HTTPS gerekir; tarayıcılar konumu yalnızca HTTPS'te (ve localhost'ta) verir.
- Saatlik ilan sınırı bağlantının IP adresine göredir. Ters vekil (nginx vb.) arkasında
  herkes tek IP görünür; bu durumda sınırı vekilde uygula.
- Oy kimliği tarayıcıda tutulur, kötü niyetli biri birden çok oy verebilir.
- Yanlış ilanı silmek için sunucuyu `ADMIN_TOKEN` ile başlat:
  `curl -X DELETE -H "Authorization: Bearer $ADMIN_TOKEN" http://127.0.0.1:8000/api/deals/1`
