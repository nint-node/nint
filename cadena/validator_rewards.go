package settlement

// Pago a los validadores (decidido el 16 dic 2026): policy.validator_reward_bps (500 = 5 %).
//
// Cada época, esa parte de los créditos de la época se aparta de todos los nodos por igual y se
// reparte a partes iguales entre los validadores activos que firmaron al menos el 90 % de los
// bloques desde la época anterior. No se crea NINT: sale de lo que la época ya reparte. Si ningún
// validador cumple, nadie pierde nada. El pago va al nodo del validador (el de su petición, o el de
// policy.genesis_validator_nodes para los del génesis) y sigue el mismo camino que cualquier pago:
// tesorería, invitaciones y el 29 % a su garantía. Así los validadores del génesis, que empiezan
// sin garantía, se la van formando y pasan a tener algo que perder si hacen trampa.

import (
	"encoding/binary"
	"fmt"
	"sort"

	storetypes "cosmossdk.io/store/types"
	sdk "github.com/cosmos/cosmos-sdk/types"
)

const ValidatorRewardMinSignedPct = 90

// {68}+pub -> bloques sin firmar y bloques vistos desde la última época liquidada.
func valEpochKey(pub []byte) []byte { return append([]byte{68}, pub...) }

func countEpochSignature(store storetypes.KVStore, pub []byte, signed bool) {
	v := store.Get(valEpochKey(pub))
	var missed, seen uint64
	if len(v) == 16 {
		missed, seen = binary.BigEndian.Uint64(v), binary.BigEndian.Uint64(v[8:])
	}
	if !signed {
		missed++
	}
	store.Set(valEpochKey(pub), binary.BigEndian.AppendUint64(binary.BigEndian.AppendUint64(nil, missed), seen+1))
}

// validatorRewards aparta la parte de los validadores de los créditos de la época y la suma a los
// nodos de los validadores que cumplen. Devuelve los créditos nuevos, la lista de nodos ordenada y la
// parte de validador de cada nodo (19 dic: esa parte no paga tesorería ni invitación; sí el 29 %).
// Siempre pone a cero los contadores de firmas.
func (e Engine) validatorRewards(ctx sdk.Context, credits map[string]int64) (map[string]int64, []string, map[string]int64) {
	p := e.policy(ctx)
	store := ctx.KVStore(e.Store)
	var eligible []string
	for _, pub := range activeValidators(store) {
		v := store.Get(valEpochKey(pub))
		store.Delete(valEpochKey(pub))
		if !p.OpenValidators || p.ValidatorRewardBps <= 0 || len(v) != 16 {
			continue
		}
		missed, seen := binary.BigEndian.Uint64(v), binary.BigEndian.Uint64(v[8:])
		rec, _ := getRecord(store, valActiveKey(pub))
		if seen > 0 && (seen-missed)*100 >= seen*ValidatorRewardMinSignedPct && validPublic(rec.Node) {
			eligible = append(eligible, rec.Node)
		}
	}
	out := make(map[string]int64, len(credits)+len(eligible))
	shares := map[string]int64{}
	for n, c := range credits {
		out[n] = c
	}
	if len(eligible) > 0 {
		sort.Strings(eligible)
		var pool int64
		for n, c := range out {
			cut := c * p.ValidatorRewardBps / 10000
			out[n] = c - cut
			pool += cut
		}
		share := pool / int64(len(eligible))
		for i, n := range eligible {
			s := share
			if i == 0 {
				s += pool - share*int64(len(eligible)) // el resto de la división, al primero
			}
			out[n] += s
			shares[n] += s
		}
		for n, c := range out {
			if c <= 0 {
				delete(out, n)
			}
		}
		ctx.EventManager().EmitEvent(sdk.NewEvent("nint_validator_rewards",
			sdk.NewAttribute("validators", fmt.Sprint(len(eligible))),
			sdk.NewAttribute("pool", fmt.Sprint(pool))))
	}
	names := make([]string, 0, len(out))
	for n := range out {
		names = append(names, n)
	}
	sort.Strings(names)
	return out, names, shares
}
