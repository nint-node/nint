package settlement

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"sort"
	"strings"

	storetypes "cosmossdk.io/store/types"
	"github.com/cosmos/cosmos-sdk/codec"
	sdk "github.com/cosmos/cosmos-sdk/types"
	"github.com/cosmos/cosmos-sdk/types/bech32"
	authtypes "github.com/cosmos/cosmos-sdk/x/auth/types"
	consensuskeeper "github.com/cosmos/cosmos-sdk/x/consensus/keeper"
)

// Cambio de prefijo (cosmos1… -> nint1…) sin perder nada: la cadena vieja se para a una altura, se
// exporta su estado entero (todos los almacenes, par a par) con las direcciones escritas de nuevo, y
// la cadena sigue desde ese estado en la altura siguiente. Las cuentas son los mismos 20 bytes: saldos,
// depósitos, invitaciones, reclamos y épocas se quedan como estaban.

// ExportedState: el estado de la cadena en una altura, listo para un génesis nuevo.
type ExportedState struct {
	ChainID string `json:"chain_id"`
	Height  int64  `json:"altura"`
	AppHash string `json:"app_hash"` // de la cadena vieja en esa altura, para comprobarlo con sus bloques
	// Almacén -> pares [clave, valor] en hexadecimal, en orden de clave.
	Stores map[string][][2]string `json:"almacenes"`
}

// ExportState lee la última altura guardada de la app y pasa las direcciones de "from" a Bech32Prefix.
// El almacén de consenso no se exporta: sus parámetros los pone el génesis nuevo.
func ExportState(app *DevnetApp, from string) (*ExportedState, error) {
	cms := app.CommitMultiStore()
	id := cms.LastCommitID()
	out := &ExportedState{ChainID: app.ChainID(), Height: id.Version, AppHash: strings.ToUpper(hex.EncodeToString(id.Hash)),
		Stores: map[string][][2]string{}}
	names := make([]string, 0, len(app.Keys))
	for n := range app.Keys {
		if n != consensuskeeper.StoreKey {
			names = append(names, n)
		}
	}
	sort.Strings(names)
	for _, name := range names {
		st := cms.GetKVStore(app.Keys[name])
		it := st.Iterator(nil, nil)
		pairs := [][2]string{}
		for ; it.Valid(); it.Next() {
			k, v := it.Key(), it.Value()
			nv, err := convertValue(app.Codec, name, k, v, from)
			if err != nil {
				it.Close()
				return nil, fmt.Errorf("%s %x: %w", name, k, err)
			}
			if bytes.Contains(k, []byte(from+"1")) || bytes.Contains(nv, []byte(from+"1")) {
				it.Close()
				return nil, fmt.Errorf("%s %x: queda una dirección %s1… sin pasar", name, k, from)
			}
			pairs = append(pairs, [2]string{hex.EncodeToString(k), hex.EncodeToString(nv)})
		}
		it.Close()
		out.Stores[name] = pairs
	}
	return out, nil
}

func convertValue(cdc codec.Codec, store string, k, v []byte, from string) ([]byte, error) {
	if !bytes.Contains(v, []byte(from)) {
		return v, nil
	}
	// Cuentas (auth): el mensaje protobuf lleva la dirección como texto.
	if store == authtypes.StoreKey && len(k) > 0 && k[0] == authtypes.AddressStoreKeyPrefix[0] {
		var acc sdk.AccountI
		if err := cdc.UnmarshalInterface(v, &acc); err != nil {
			return nil, err
		}
		raw := accountAddressString(acc)
		hrp, b, err := bech32.DecodeAndConvert(raw)
		if err != nil || hrp != from {
			return nil, fmt.Errorf("cuenta %q: %v", raw, err)
		}
		if !setAccountAddressString(acc, sdk.AccAddress(b).String()) {
			return nil, fmt.Errorf("tipo de cuenta desconocido: %T", acc)
		}
		return cdc.MarshalInterface(acc)
	}
	// Almacenes con JSON (política, propuestas, validadores, trabajos…): se cambian las cadenas que son
	// una dirección; el resto del JSON queda igual en contenido.
	if t := bytes.TrimSpace(v); len(t) > 0 && (t[0] == '{' || t[0] == '[') && json.Valid(t) {
		d := json.NewDecoder(bytes.NewReader(t))
		d.UseNumber()
		var x any
		if err := d.Decode(&x); err != nil {
			return nil, err
		}
		var buf bytes.Buffer
		e := json.NewEncoder(&buf)
		e.SetEscapeHTML(false)
		if err := e.Encode(convertJSON(x, from)); err != nil {
			return nil, err
		}
		return bytes.TrimRight(buf.Bytes(), "\n"), nil
	}
	return v, nil
}

// accountAddressString: la dirección guardada en la cuenta, tal cual (sin pasar por el prefijo actual).
func accountAddressString(acc sdk.AccountI) string {
	if b, ok := acc.(*authtypes.BaseAccount); ok {
		return b.Address
	}
	if m, ok := acc.(*authtypes.ModuleAccount); ok && m.BaseAccount != nil {
		return m.BaseAccount.Address
	}
	return ""
}

func setAccountAddressString(acc sdk.AccountI, a string) bool {
	if b, ok := acc.(*authtypes.BaseAccount); ok {
		b.Address = a
		return true
	}
	if m, ok := acc.(*authtypes.ModuleAccount); ok && m.BaseAccount != nil {
		m.BaseAccount.Address = a
		return true
	}
	return false
}

func convertJSON(x any, from string) any {
	switch t := x.(type) {
	case string:
		return convertAddress(t, from)
	case []any:
		for i := range t {
			t[i] = convertJSON(t[i], from)
		}
		return t
	case map[string]any:
		out := make(map[string]any, len(t))
		for k, v := range t {
			out[convertAddress(k, from)] = convertJSON(v, from)
		}
		return out
	}
	return x
}

// convertAddress: "cosmos1…" (o cosmosvaloper1…, etc.) -> la misma con el prefijo nuevo; lo demás igual.
func convertAddress(s, from string) string {
	if !strings.HasPrefix(s, from) {
		return s
	}
	hrp, b, err := bech32.DecodeAndConvert(s)
	if err != nil || !strings.HasPrefix(hrp, from) {
		return s
	}
	n, err := bech32.ConvertAndEncode(Bech32Prefix+strings.TrimPrefix(hrp, from), b)
	if err != nil {
		return s
	}
	return n
}

// importState escribe un estado exportado en los almacenes (InitChain de la cadena nueva).
func importState(ctx sdk.Context, keys map[string]*storetypes.KVStoreKey, raw []byte) error {
	var st ExportedState
	if err := json.Unmarshal(raw, &st); err != nil {
		return err
	}
	if len(st.Stores) == 0 {
		return errors.New("estado importado vacío")
	}
	for name, pairs := range st.Stores {
		key, ok := keys[name]
		if !ok || name == consensuskeeper.StoreKey {
			return fmt.Errorf("almacén desconocido en el estado importado: %s", name)
		}
		store := ctx.KVStore(key)
		for _, p := range pairs {
			k, err1 := hex.DecodeString(p[0])
			v, err2 := hex.DecodeString(p[1])
			if err1 != nil || err2 != nil || len(k) == 0 {
				return fmt.Errorf("par mal escrito en %s", name)
			}
			store.Set(k, v)
		}
	}
	return nil
}
