SELECT a.Id, a.Name, a.Statut_du_Compte__c AS statut
                FROM staging_account a
				WHERE a.Id NOT LIKE '001CIE0000%'
				  AND a.Name NOT LIKE '%SAMPLE%'
				  AND a.Name NOT LIKE '%test%'
				  AND a.Name NOT LIKE '%inacti%'
				  AND a.CreatedDate >= '2023-09-01T07:16:31.000+0000'
                  AND a.Decede__pc = '0'
				  AND a.Statut_du_Compte__c IN (
					  'Actif',
					  'Ne_pas_contacter',
					  'À l''étranger',
					  'En négociation'
				  )
                  AND COALESCE(a.IsPersonAccount, 0) = 0
                  AND NOT EXISTS (
                        SELECT 1 FROM staging_contact ct
                        WHERE ct.AccountId = a.Id)
                ORDER BY a.Name