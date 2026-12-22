# coding=utf-8
#! python3
from bs4 import BeautifulSoup
import requests
import funkcyjki as f
import statistics
import json
import datetime
import os
import re
import pathlib
import time

ENV = pathlib.Path(__file__).resolve().parent / '.env'
NAGLOWKI = {
      'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36',
      'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
      'Accept-Language': 'pl-PL,pl;q=0.9,en;q=0.8',
      'Accept-Encoding': 'gzip, deflate',
      'Upgrade-Insecure-Requests': '1',
      'Sec-Fetch-Dest': 'document', 'Sec-Fetch-Mode': 'navigate',
      'Sec-Fetch-Site': 'none', 'Sec-Fetch-User': '?1',
}
NAGLOWKI_BOT = {'User-Agent': 'ZIK-cennik/1.0 (prywatny projekt, 1 zapytanie dziennie)'}

def wczytajEnv(sciezka=ENV):
	"""Wczytuje zmienne z .env lezacego obok tego pliku.

	Sciezka liczona od __file__, nie od CWD - cron startuje w $HOME.
	Nie nadpisuje zmiennych juz obecnych w srodowisku, wiec da sie
	podmienic klucz na czas testu: FIXER_API_KEY=inny python3 zik.py
	"""
	if not sciezka.exists():
		return
	for linia in sciezka.read_text(encoding='utf-8').splitlines():
		linia = linia.strip()
		if not linia or linia.startswith('#'):
			continue
		if linia.startswith('export '):
			linia = linia[len('export '):]
		klucz, znak, wartosc = linia.partition('=')
		if not znak:
			continue
		os.environ.setdefault(klucz.strip(), wartosc.strip().strip('\'"'))

wczytajEnv()

def pobierzSoup(url, headers=None):
	try:
		page = requests.get(url, headers=headers or NAGLOWKI, timeout=15)
	except requests.RequestException as e:
		raise RuntimeError(f'[transport] {type(e).__name__}') from None
	if page.status_code != 200:
		raise RuntimeError(f'[protokol] HTTP {page.status_code} dla {url[:60]}')
	return BeautifulSoup(page.content, 'html.parser')

def waluty():
	fixer_api_key = os.environ.get('FIXER_API_KEY')
	if not fixer_api_key:
		raise RuntimeError(f'brak FIXER_API_KEY - sprawdz {ENV}')
	url = f"https://data.fixer.io/api/latest?access_key={fixer_api_key}&symbols=USD,PLN,XAU,CHF"

	# warstwa 1: TRANSPORT - siec, DNS, timeout.
	try:
		response = requests.get(url, timeout=15)
	except requests.RequestException as e:
		raise RuntimeError(f'fixer.io [transport] {type(e).__name__}') from None

	# warstwa 2: PROTOKOL - HTTP 4xx/5xx nie rzuca samo z siebie.
	if response.status_code != 200:
		raise RuntimeError(f'fixer.io [protokol] HTTP {response.status_code}')

	# warstwa 3: FORMAT - cialo moze nie byc JSON-em (strona techniczna, proxy).
	try:
		parsed = json.loads(response.text)
	except ValueError:
		raise RuntimeError(f'fixer.io [format] nie JSON: {response.text[:80]!r}') from None

	# warstwa 4a: TRESC - fixer zglasza blad przez success:false (np. limit API).
	if not parsed.get('success'):
		raise RuntimeError(f'fixer.io [tresc] blad API: {parsed.get("error")}')

	# warstwa 4b: TRESC - brakujace lub zerowe kursy. "not rates.get(s)" lapie
	rates = parsed.get('rates') or {}
	brakujace = [s for s in ('PLN', 'USD', 'XAU', 'CHF') if not rates.get(s)]
	if brakujace:
		raise RuntimeError(f'fixer.io [tresc] brak lub zerowe kursy: {brakujace}')

	pln = float(rates['PLN'])
	return {'eur': pln,
			'xau': pln/float(rates['XAU']),
			'chf': pln/float(rates['CHF']),
			'usd': pln/float(rates['USD'])}


def bigmac(url):
	pozycje = szukajJsonLD(getJsonLD(url), 'MenuItem')
	if not pozycje:
		raise ValueError('[tresc] brak pozycji MenuItem')
	trafienia = [p for p in pozycje if p.get('name') == 'Big Mac®']
	if not trafienia:
		podobne = sorted({p.get('name','') for p in pozycje if 'Mac' in p.get('name','')})
		raise ValueError(f'[tresc] brak pozycji wsrod {len(pozycje)}; podobne: {podobne}')
	of = trafienia[0].get('offers')
	if isinstance(of, list):
		of = of[0] if of else None
	if not isinstance(of, dict):
		raise ValueError(f'[tresc] bez oferty: offers={of!r}')
	cena = of.get('price')
	if not cena:
		raise ValueError(f'[tresc] bez ceny: oferta={of!r}')
	return f.zrobCene(cena)

def getJsonLD(url, headers=None):
	soup = pobierzSoup(url, headers)
	if soup.head is None or soup.head.title.get_text(strip=True) == "":
		raise RuntimeError(f'jsonld [antybot]  dla {url[:60]}')
	encje = []
	for tag in soup.find_all('script', type='application/ld+json'):
		try:
			dane = json.loads(tag.get_text())
		except ValueError:
			continue                                   # zepsuty blok pomijamy
		if isinstance(dane, list):
			encje.extend(dane)                         # kształt 2
		elif isinstance(dane, dict) and '@graph' in dane:
			encje.extend(dane['@graph'])               # kształt 3
		else:
			encje.append(dane)                         # kształt 1 - tu append je
	return encje

def szukajJsonLD(dane, typ):
	znalezione = []
	def przejdz(obiekt):
		if isinstance(obiekt, dict):
			tp = obiekt.get('@type')
			if tp == typ or (isinstance(tp, list) and typ in tp):
				znalezione.append(obiekt)
			for wartosc in obiekt.values():
				przejdz(wartosc)
		elif isinstance(obiekt, list):
			for wartosc in obiekt:
				przejdz(wartosc)
	przejdz(dane)
	return znalezione

def getPage(url):
	return pobierzSoup(url).prettify()

def printPage(url):
	kod = pobierzSoup(url).prettify()
	with open("s.html", "w") as plik:
		plik.write(kod)

def bladTresci(soup,opis):
	title = soup.title.get_text(strip=True) if soup.title is not None else 'brak tytulu'
	raise ValueError(f'[tresc] brak {opis}. Strona: "{title}", {len(str(soup))} B')

def getPageClass(url,klasa):
	soup = pobierzSoup(url)
	element = soup.find(class_=klasa)
	if element is None:
		bladTresci(soup, f"Nie znaleziono elementu {klasa}")
	return element

def getPageClassAll(url,klasa):
	return pobierzSoup(url).find_all(class_=klasa)

def otomoto(url):
	rok = str(int(datetime.date.today().year)-3)
	url = url.replace("2018",rok)
	kwota = []
	for i in range(1,30):
		oferty = szukajJsonLD(getJsonLD(url + '&page='+str(i)), 'Offer')
		ceny_strony = [float(o['priceSpecification']['price'])
									for o in oferty
									if o.get('priceSpecification', {}).get('price')]
		if len(ceny_strony)<1:
			break
		kwota.extend(ceny_strony)
		time.sleep(1)
	if len(kwota)<1:
		raise ValueError("[tresc] brak offert")
	return [f.zrobCene(statistics.mean(kwota)),f.zrobCene(statistics.median(kwota))]

FRISCO_API = 'https://www.frisco.pl/app/commerce/api/v1/offer/products/query'
def friscoApi(url):
	pid = re.search(r'pid,(\d+)', url).group(1)
	fraza = re.search(r'/n,([^/]+)', url).group(1).replace('-', ' ') # 'zywiec piwo 4x500ml (puszka)'
	r = requests.get(FRISCO_API, params={'search': fraza}, headers={**NAGLOWKI, 'Accept': 'application/json'}, timeout=15)
	if (r.status_code != 200):
		raise ValueError (f'[protokol] HTTP {r.status_code}')
	try:
		dane = r.json()
	except ValueError:
		raise RuntimeError(f'[format] nie JSON: {r.text[:80]!r}') from None
	for x in dane['products']:
		if x['product']['id'] == pid:
			return f.zrobCene(x['product']['price']['price'])
	raise ValueError(f'[tresc] brak produktu {pid} w wynikach dla "{fraza}"')

def frisco(url):
	soup = pobierzSoup(url)
	cena = soup.find(class_='f-pdp__price-amount--highlighted')
	if cena is None:
		cena = soup.find(class_='f-pdp__price-amount--emphasized')
		if cena is None:
			raise ValueError('[tresc] Nieznaleziono ceny')
	cena = f.zrobCene(cena.get_text())
	if cena == 0.0:
		raise ValueError('[tresc] Cena równa 0.0')
	return cena

def kazar(url):
	cena = getPageClass(url,'price').get_text().replace(",-","")
	return f.zrobCene(cena)

def fryzjer(url):
	headers = {**NAGLOWKI,
					'Accept': 'application/json',
					'Referer': 'https://jld.pl/',
					'X-API-Version': '4',
					'X-Client-Name': 'web',
					'X-Brand': 'JLD'}
	r = requests.get(url, headers=headers, timeout=15)
	if (r.status_code != 200):
		raise ValueError (f"[protokol] stronka sie zepsuła: {r.status_code}")
	pozycje = r.json()['items']
	for x in pozycje:
		if x['name'] == "Mycie z masażem, strzyżenie":
			return f.zrobCene(x['price'])
	raise ValueError ("[tresc] nie ma danych")

def prad(url):
	soup = pobierzSoup(url, NAGLOWKI_BOT)
	cena = soup.select_one('.total .big')
	if cena is None:
		bladTresci(soup,"Nie znaleziono .total i .big")
	return f.zrobCene(cena.get_text())

def m2(url):
	kod = getPage(url)
	cena = re.search(r'Średnia cena:.*?\(\s*([\d\s\xa0]+)\s*zł/m', kod, re.S)
	if cena:
		cena = cena.group()
		beg = cena.find('(')+1
		kwota = cena[beg:beg+7]
	else:
		raise ValueError('[tresc] brak matchu Średniej Ceny')
	return f.zrobCene(kwota)


def karma(url):
	kwota = getPageClassAll(url,'price__value price__value_bold js__price-value')[1].get_text()
	return f.zrobCene(kwota)

def aspiryna(url):
	produkt = None
	for encja in getJsonLD(url):
		tp = encja.get('@type')
		if tp == 'Product' or (isinstance(tp, list) and 'Product' in tp):
			produkt = encja
			break
	if produkt is None:
		raise ValueError('[tresc] brak encji Product w JSON-LD')
	of = produkt.get('offers')
	if isinstance(of, list):
		of = of[0]
	cena = of.get('price')
	return f.zrobCene(cena)

def rolex(url):
	produkt = szukajJsonLD(getJsonLD(url), 'Product')
	if len(produkt) == 0:
		raise ValueError('[tresc] brak encji Product w JSON-LD')
	of = produkt[0].get('offers')
	if isinstance(of, list):
		of = of[0] if of else None
	if not isinstance(of, dict):
		raise ValueError(f'[tresc] bez oferty: offers={of!r}')
	cena = of.get('price')
	if not cena:
		raise ValueError(f'[tresc] bez ceny: oferta={of!r}')
	return f.zrobCene(cena)

def benzyna(url):
	return f.zrobCene(getPageClass(url,'price').get_text())

def kindl(url):
	kod = pobierzSoup(url)
	blok = kod.find(class_='h2 price')
	if blok is None:
		bladTresci(kod, "nie znaleziono h2 price")
	cena = blok.find(attrs={'itemprop': 'price'})
	if cena is None:
		bladTresci(kod, "nie znaleziono itemprop: price")
	return f.zrobCene(cena.get('content'))

def kasjer(url):
	return f.zrobCene(getPageClass(url,'salary-info-value').get_text())

def alkohol(url):
	kwota = getPageClassAll(url,'price')[1].get_text()
	return f.zrobCene(kwota)

def lot(url):
	miesiac = ((datetime.date.today()+datetime.timedelta(days=90))).replace(day=1)
	params = {'outboundMonthOfDate': miesiac.isoformat(),
					'currency': 'PLN',
					'market': 'pl-pl'}
	try:
		response = requests.get(url, headers=NAGLOWKI, timeout=15, params=params)
	except requests.RequestException as e:
		raise RuntimeError(f'[transport] {type(e).__name__}') from None
	if response.status_code != 200:
		raise RuntimeError(f'[protokol] HTTP {response.status_code}')
	try:
		r = json.loads(response.text)
	except ValueError:
		raise RuntimeError(f'[format] nie JSON: {response.text[:80]!r}') from None
	loty = r["outbound"]["fares"]
	ceny =[]
	for l in loty:
		if l.get('price') is None:
			continue
		ceny.append(l['price']['value'])
	return f.zrobCene(statistics.median(ceny))

def upc(url):
	strona = getPage(url)
	kwota = strona.find('v-rich-text__old-price')
	strona=strona[kwota:kwota+100]
	kwota = strona.find('003E')
	return f.zrobCene(strona[kwota+4:kwota+6])


def telefon(url):
	idProduktu = url.rstrip('/').split('/')[-1]        # '29761'
	oferty = szukajJsonLD(getJsonLD(url), 'Offer')
	trafione = [o for o in oferty
	if o.get('price') and o.get('@id', '').endswith('/' + idProduktu)]
	if not trafione:
			raise ValueError(f'[tresc] brak oferty z cena dla produktu {idProduktu}')
	return f.zrobCene(trafione[0]['price'])

def lekarz(url):
	lek = getPageClassAll(url,'m-0 text-nowrap font-weight-bold')
	kwota = []
	for x in lek:
		# print("####",x,"####")
		x = x.get_text()[20:].strip()
		# print("@@@@@",x,"@@@@")
		kwota.append(f.zrobCene(x))
	return [f.zrobCene(statistics.mean(kwota)),f.zrobCene(statistics.median(kwota))]
