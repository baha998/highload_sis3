package catalog

import (
	"errors"
	"testing"
)

func TestProductValidation(t *testing.T) {
	base := Fields{SKU: " SKU ", Title: " Lamp ", CategoryID: 1, BrandID: 1}
	if err := base.Validate(); err != nil || base.SKU != "SKU" || base.Title != "Lamp" || base.Images == nil || base.Attributes == nil {
		t.Fatalf("normalize supported defaults: %+v, %v", base, err)
	}
	for name, change := range map[string]func(*Fields){
		"title":     func(f *Fields) { f.Title = " " },
		"price":     func(f *Fields) { f.Price = -1 },
		"brand":     func(f *Fields) { f.BrandID = 0 },
		"image":     func(f *Fields) { f.Images = []string{"file:///tmp/example"} },
		"attribute": func(f *Fields) { f.Attributes = map[string]string{"invalid.key": "value"} },
	} {
		t.Run(name, func(t *testing.T) {
			f := base
			change(&f)
			if !errors.Is(f.Validate(), ErrInvalid) {
				t.Fatal("expected validation error")
			}
		})
	}
	stock := false
	price := int64(0)
	f, err := (Patch{Version: 1, InStock: &stock, Price: &price}).Merge(Fields{SKU: "SKU", Title: "Lamp", CategoryID: 1, BrandID: 1, InStock: true, Price: 100})
	if err != nil || f.InStock || f.Price != 0 {
		t.Fatalf("explicit zero values: %+v, %v", f, err)
	}
}
