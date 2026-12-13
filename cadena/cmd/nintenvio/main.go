// nintenvio: monedero mínimo de línea de comandos para enviar NINT sin Keplr.
//
// Guarda cada llave en un archivo propio (solo legible por su dueño) dentro de la carpeta
// actual y habla con la API pública de la red (por defecto https://nint.ch/api).
//
//	nintenvio nueva NOMBRE                 crea la llave NOMBRE.key y muestra su dirección
//	nintenvio direccion NOMBRE             muestra la dirección de NOMBRE.key
//	nintenvio saldo DIRECCION|NOMBRE       muestra el saldo en NINT
//	nintenvio enviar NOMBRE DESTINO CANTIDAD   envía CANTIDAD NINT (p. ej. 0.5) desde NOMBRE.key
//
// Opciones (antes de la orden): --api URL, --red CHAIN_ID, --si (no pedir confirmación).
package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/rand"
	"encoding/base64"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"strconv"
	"strings"
	"time"

	sdkmath "cosmossdk.io/math"
	"github.com/cosmos/cosmos-sdk/crypto/keys/secp256k1"
	sdk "github.com/cosmos/cosmos-sdk/types"
	banktypes "github.com/cosmos/cosmos-sdk/x/bank/types"
	nint "nint.local/cosmos-proof"
)

const denom = "unint"

var api, chainID string
var assumeYes bool
var httpc = &http.Client{Timeout: 30 * time.Second}

func main() {
	flag.StringVar(&api, "api", "https://nint.ch/api", "API REST de la red")
	flag.StringVar(&chainID, "red", "nint-nodos-2", "identificador de la red")
	flag.BoolVar(&assumeYes, "si", false, "no pedir confirmación al enviar")
	flag.Usage = usage
	flag.Parse()
	api = strings.TrimRight(api, "/")
	a := flag.Args()
	if len(a) == 0 {
		usage()
		os.Exit(2)
	}
	var err error
	switch {
	case a[0] == "nueva" && len(a) == 2:
		err = cmdNew(a[1])
	case a[0] == "direccion" && len(a) == 2:
		var k *secp256k1.PrivKey
		if k, err = loadKey(a[1]); err == nil {
			fmt.Println(addr(k))
		}
	case a[0] == "saldo" && len(a) == 2:
		err = cmdBalance(a[1])
	case a[0] == "enviar" && len(a) == 4:
		err = cmdSend(a[1], a[2], a[3])
	default:
		usage()
		os.Exit(2)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "Error:", err)
		os.Exit(1)
	}
}

func usage() {
	fmt.Fprint(os.Stderr, `Uso:
  ./nintenvio nueva NOMBRE                   crea una llave nueva (NOMBRE.key) y muestra su dirección
  ./nintenvio direccion NOMBRE               muestra la dirección de NOMBRE.key
  ./nintenvio saldo DIRECCION_o_NOMBRE       muestra el saldo
  ./nintenvio enviar NOMBRE DESTINO CANTIDAD envía CANTIDAD NINT (ej. 0.5) desde NOMBRE.key a DESTINO
`)
}

func keyFile(name string) string {
	if strings.HasSuffix(name, ".key") {
		return name
	}
	return name + ".key"
}

func addr(k *secp256k1.PrivKey) string { return sdk.AccAddress(k.PubKey().Address()).String() }

func cmdNew(name string) error {
	path := keyFile(name)
	if _, err := os.Stat(path); err == nil {
		return fmt.Errorf("%s ya existe; no la sobrescribo", path)
	}
	raw := make([]byte, 32)
	if _, err := rand.Read(raw); err != nil {
		return err
	}
	k := &secp256k1.PrivKey{Key: raw}
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
	if err != nil {
		return err
	}
	if _, err := f.Write(raw); err != nil {
		f.Close()
		return err
	}
	if err := f.Close(); err != nil {
		return err
	}
	fmt.Printf("Llave creada: %s (no la compartas; quien la tenga puede mover sus NINT)\nDirección:    %s\n", path, addr(k))
	return nil
}

func loadKey(name string) (*secp256k1.PrivKey, error) {
	raw, err := os.ReadFile(keyFile(name))
	if err != nil {
		return nil, err
	}
	if len(raw) != 32 {
		return nil, fmt.Errorf("%s no es una llave válida", keyFile(name))
	}
	return &secp256k1.PrivKey{Key: raw}, nil
}

func resolveAddr(s string) (string, error) {
	if strings.HasPrefix(s, "cosmos1") {
		if _, err := sdk.AccAddressFromBech32(s); err != nil {
			return "", fmt.Errorf("dirección no válida: %v", err)
		}
		return s, nil
	}
	k, err := loadKey(s)
	if err != nil {
		return "", err
	}
	return addr(k), nil
}

func getJSON(path string, out any) (int, error) {
	resp, err := httpc.Get(api + path)
	if err != nil {
		return 0, err
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	if resp.StatusCode != 200 {
		return resp.StatusCode, fmt.Errorf("la red respondió %d: %s", resp.StatusCode, strings.TrimSpace(string(body)))
	}
	return 200, json.Unmarshal(body, out)
}

func balance(a string) (sdkmath.Int, error) {
	var r struct {
		Balance struct{ Amount string } `json:"balance"`
	}
	if _, err := getJSON("/cosmos/bank/v1beta1/balances/"+a+"/by_denom?denom="+denom, &r); err != nil {
		return sdkmath.Int{}, err
	}
	if r.Balance.Amount == "" {
		return sdkmath.ZeroInt(), nil
	}
	n, ok := sdkmath.NewIntFromString(r.Balance.Amount)
	if !ok {
		return sdkmath.Int{}, fmt.Errorf("saldo ilegible %q", r.Balance.Amount)
	}
	return n, nil
}

func fmtNINT(u sdkmath.Int) string {
	return strings.TrimRight(strings.TrimRight(sdkmath.LegacyNewDecFromIntWithPrec(u, 6).String(), "0"), ".") + " NINT"
}

func cmdBalance(s string) error {
	a, err := resolveAddr(s)
	if err != nil {
		return err
	}
	b, err := balance(a)
	if err != nil {
		return err
	}
	fmt.Printf("%s\nSaldo: %s\n", a, fmtNINT(b))
	return nil
}

func parseAmount(s string) (sdkmath.Int, error) {
	s = strings.ReplaceAll(strings.TrimSpace(s), ",", ".")
	d, err := sdkmath.LegacyNewDecFromStr(s)
	if err != nil || !d.IsPositive() {
		return sdkmath.Int{}, fmt.Errorf("cantidad no válida %q (ejemplo: 0.5)", s)
	}
	u := d.MulInt64(1_000_000)
	if !u.IsInteger() {
		return sdkmath.Int{}, errors.New("como máximo 6 decimales")
	}
	return u.TruncateInt(), nil
}

func cmdSend(from, to, amount string) error {
	k, err := loadKey(from)
	if err != nil {
		return err
	}
	fromAddr := addr(k)
	toAddr, err := resolveAddr(to)
	if err != nil {
		return err
	}
	if toAddr == fromAddr {
		return errors.New("origen y destino son la misma dirección")
	}
	u, err := parseAmount(amount)
	if err != nil {
		return err
	}
	bal, err := balance(fromAddr)
	if err != nil {
		return err
	}
	if bal.LT(u) {
		return fmt.Errorf("saldo insuficiente: tienes %s y quieres enviar %s", fmtNINT(bal), fmtNINT(u))
	}
	var acc struct {
		Info struct {
			AccountNumber string `json:"account_number"`
			Sequence      string `json:"sequence"`
		} `json:"info"`
	}
	if _, err := getJSON("/cosmos/auth/v1beta1/account_info/"+fromAddr, &acc); err != nil {
		return fmt.Errorf("no encuentro la cuenta de origen en la red: %v", err)
	}
	num, err1 := strconv.ParseUint(acc.Info.AccountNumber, 10, 64)
	seq, err2 := strconv.ParseUint(acc.Info.Sequence, 10, 64)
	if err1 != nil || err2 != nil {
		return errors.New("respuesta de cuenta ilegible")
	}
	fmt.Printf("Red:     %s\nDe:      %s (saldo %s)\nPara:    %s\nCantidad: %s\n", chainID, fromAddr, fmtNINT(bal), toAddr, fmtNINT(u))
	if !assumeYes {
		fmt.Print("¿Enviar? Escribe si y pulsa Enter: ")
		line, _ := bufio.NewReader(os.Stdin).ReadString('\n')
		if strings.ToLower(strings.TrimSpace(line)) != "si" && strings.ToLower(strings.TrimSpace(line)) != "sí" {
			fmt.Println("Cancelado. No se ha enviado nada.")
			return nil
		}
	}
	msg := banktypes.NewMsgSend(sdk.MustAccAddressFromBech32(fromAddr), sdk.MustAccAddressFromBech32(toAddr), sdk.NewCoins(sdk.NewCoin(denom, u)))
	txBytes, err := nint.SignTx(context.Background(), nint.TxConfigForClients(), k, chainID, num, seq, msg)
	if err != nil {
		return err
	}
	body, _ := json.Marshal(map[string]string{"tx_bytes": base64.StdEncoding.EncodeToString(txBytes), "mode": "BROADCAST_MODE_SYNC"})
	resp, err := httpc.Post(api+"/cosmos/tx/v1beta1/txs", "application/json", bytes.NewReader(body))
	if err != nil {
		return err
	}
	rb, _ := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	resp.Body.Close()
	var br struct {
		TxResponse struct {
			Code   int    `json:"code"`
			TxHash string `json:"txhash"`
			RawLog string `json:"raw_log"`
		} `json:"tx_response"`
	}
	if resp.StatusCode != 200 || json.Unmarshal(rb, &br) != nil {
		return fmt.Errorf("la red rechazó el envío (%d): %s", resp.StatusCode, strings.TrimSpace(string(rb)))
	}
	if br.TxResponse.Code != 0 {
		return fmt.Errorf("la red rechazó el envío: %s", br.TxResponse.RawLog)
	}
	h := br.TxResponse.TxHash
	fmt.Println("Enviado. Esperando a que entre en un bloque… (recibo", h+")")
	for i := 0; i < 30; i++ {
		time.Sleep(2 * time.Second)
		var tr struct {
			TxResponse struct {
				Code   int    `json:"code"`
				Height string `json:"height"`
				RawLog string `json:"raw_log"`
			} `json:"tx_response"`
		}
		if code, err := getJSON("/cosmos/tx/v1beta1/txs/"+h, &tr); err == nil {
			if tr.TxResponse.Code != 0 {
				return fmt.Errorf("el envío entró en el bloque %s pero falló: %s", tr.TxResponse.Height, tr.TxResponse.RawLog)
			}
			fmt.Printf("Hecho: confirmado en el bloque %s.\n", tr.TxResponse.Height)
			nb, _ := balance(fromAddr)
			fmt.Printf("Saldo que queda en el origen: %s\n", fmtNINT(nb))
			return nil
		} else if code != 404 && code != 400 && code != 0 {
			return err
		}
	}
	return errors.New("no se confirmó en 60 s; mira el saldo en un rato antes de repetir (no repitas a ciegas)")
}
